"""
Unified session history API.
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import re
import sqlite3
import time
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field, field_validator, model_validator

from deeptutor.core.assessment import ASSESSMENT_RESULTS, result_of
from deeptutor.learning.storage import LearningStore
from deeptutor.reading.catalog_store import ReadingCatalogStore
from deeptutor.response_languages import validate_reply_language_override
from deeptutor.services.file_io import open_database
from deeptutor.services.session import get_session_store, get_sqlite_session_store
from deeptutor.services.session.organization import (
    list_all_sessions_snapshot,
    validate_parent_assignment,
)
from deeptutor.services.session.provider_response_state import (
    redact_private_message_metadata as _redact_provider_state_metadata,
)
from deeptutor.services.session.search import MAX_SEARCH_PAGE, MAX_SEARCH_QUERY_CHARS
from deeptutor.services.storage.attachment_store import get_attachment_store

logger = logging.getLogger(__name__)

router = APIRouter()
_LEGACY_TIMED_MEDIA_ID = re.compile(r"^[0-9a-f]{16,64}$")


def _chat_history_db() -> Path:
    from deeptutor.services.path_service import get_path_service

    return get_path_service().get_user_root() / "chat_history.db"


@router.get("/{session_id}/diagnostics")
async def session_diagnostics(session_id: str) -> dict[str, Any]:
    """Latest turn and recent tool names for an in-app error report."""
    db = _chat_history_db()
    if not db.is_file():
        return {"session_id": session_id, "turn_id": "", "status": "", "tools": []}
    connection = open_database(db, read_only=True)
    try:
        connection.row_factory = sqlite3.Row
        turn = connection.execute(
            "select id,status from turns where session_id=? order by rowid desc limit 1",
            (session_id,),
        ).fetchone()
        if turn is None:
            return {"session_id": session_id, "turn_id": "", "status": "", "tools": []}
        tools: list[str] = []
        for row in connection.execute(
            "select metadata_json from turn_events where turn_id=? "
            "and type='tool_call' order by seq asc limit 40",
            (turn["id"],),
        ):
            try:
                metadata = json.loads(row["metadata_json"] or "{}")
            except ValueError:
                continue
            name = metadata.get("tool_name") or (metadata.get("tool") or {}).get("name")
            if name:
                tools.append(str(name))
        runs: list[dict[str, Any]] = []
        for name in tools:
            if runs and runs[-1]["name"] == name:
                runs[-1]["count"] += 1
            else:
                runs.append({"name": name, "count": 1})
        from deeptutor.services.path_service import get_path_service

        rejections: list[dict[str, Any]] = []
        rejection_path = (
            get_path_service().workspace_root
            / "reports"
            / "question_contract_rejections.json"
        )
        if rejection_path.is_file():
            try:
                raw = json.loads(rejection_path.read_text("utf-8"))
                if isinstance(raw, list):
                    rejections = raw[-10:]
            except Exception:
                rejections = []
        metrics: dict[str, Any] = {}
        metrics_path = (
            get_path_service().workspace_root
            / "reports"
            / "question_contract_metrics.json"
        )
        if metrics_path.is_file():
            try:
                raw_metrics = json.loads(metrics_path.read_text("utf-8"))
                if isinstance(raw_metrics, dict):
                    metrics = raw_metrics
            except Exception:
                metrics = {}
        return {
            "session_id": session_id,
            "turn_id": turn["id"],
            "status": turn["status"],
            "tools": tools[:20],
            "tool_runs": runs[:10],
            "question_contract_rejections": rejections,
            "question_contract_metrics": metrics,
        }
    finally:
        connection.close()


@router.post("/{session_id}/cancel")
async def cancel_session_turns(session_id: str):
    """Cancel every running turn in this conversation (reconnect-safe Stop)."""
    store = get_session_store()
    turns = _turn_application_service()
    cancelled: list[str] = []
    for turn in await store.list_active_turns(session_id):
        if await turns.cancel_turn_and_wait(turn["id"]):
            cancelled.append(turn["id"])
    return {"session_id": session_id, "cancelled": cancelled}


@router.post("/{session_id}/answer-now")
async def answer_now(session_id: str):
    """Stop waiting for the rest of an attached scan and answer with the pages that are there."""
    from deeptutor.services.session import attachment_reading

    waiting = bool(await get_session_store().list_active_turns(session_id))
    return {"session_id": session_id, "ended": waiting and attachment_reading.answer_now(session_id)}


@router.post("/{session_id}/diagnostics")
async def upload_session_diagnostics(session_id: str, payload: dict) -> dict[str, Any]:
    """Persist an in-app report and optional screenshot under the workspace."""
    from deeptutor.services.path_service import get_path_service

    root = get_path_service().workspace_root / "reports"
    root.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    stem = f"{stamp}-{re.sub(r'[^A-Za-z0-9_.-]', '_', session_id)[:80]}"
    report_path = root / f"{stem}.json"
    report = {**payload, "session_id": session_id, "uploaded_at": time.time()}
    screenshot = report.pop("screenshot", "")
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), "utf-8")
    screenshot_path = ""
    if isinstance(screenshot, str) and screenshot.startswith("data:image/"):
        header, _, encoded = screenshot.partition(",")
        suffix = ".png" if "png" in header else ".webp" if "webp" in header else ".jpg"
        image_path = root / f"{stem}{suffix}"
        image_path.write_bytes(base64.b64decode(encoded))
        screenshot_path = str(image_path)
    return {
        "report_path": str(report_path),
        "screenshot_path": screenshot_path,
    }



def _turn_application_service():
    from deeptutor.app.container import get_application_container

    return get_application_container().turns


class SessionRenameRequest(BaseModel):
    title: str = Field(..., min_length=1, max_length=100)


class BranchSelectionRequest(BaseModel):
    """Edit-branch picker state: `{parent_message_id: chosen_child_id}`.

    Stored inside the session preferences blob so it survives reloads
    without a dedicated column.
    """

    selected_branches: dict[str, int] = Field(default_factory=dict)


class SessionOrganizationRequest(BaseModel):
    """User-controlled organization metadata stored with the conversation."""

    course_id: str | None = None
    workspace_id: str | None = None
    parent_session_id: str | None = None
    session_kind: Literal["chat", "selection_tutor", "immersive_reading"] | None = None
    pinned: bool | None = None
    archived: bool | None = None


class SessionReplyLanguageRequest(BaseModel):
    language: str | None

    @field_validator("language")
    @classmethod
    def _supported_language(cls, value: str | None) -> str | None:
        return validate_reply_language_override(value)


class QuizResultItem(BaseModel):
    question_id: str = ""
    question: str = Field(..., min_length=1)
    question_type: str = ""
    options: dict[str, str] | None = None
    user_answer: str = ""
    correct_answer: str = ""
    explanation: str | None = ""
    difficulty: str | None = ""
    is_correct: bool = False
    # "ungraded" while nobody has judged a written answer. Empty: ``is_correct``
    # decides, as it did before there was a result.
    result: str = ""

    @field_validator("result", mode="before")
    @classmethod
    def _known_result(cls, v):
        return v if v in ASSESSMENT_RESULTS else ""

    @model_validator(mode="after")
    def _result_decides(self):
        if self.result:
            self.is_correct = self.result == "correct"
        return self

    @field_validator("options", mode="before")
    @classmethod
    def _coerce_options(cls, v):
        return v if isinstance(v, dict) else {}

    @field_validator("explanation", "difficulty", mode="before")
    @classmethod
    def _coerce_str(cls, v):
        return v if isinstance(v, str) else ""


class QuizResultsRequest(BaseModel):
    answers: list[QuizResultItem] = Field(default_factory=list)
    turn_id: str = ""


_QUIZ_VERDICTS = {
    "correct": "Correct",
    "incorrect": "Incorrect",
    "partial": "Partly correct",
    "ungraded": "Not judged yet",
    "voided": "Withdrawn",
}


def _format_quiz_results_message(answers: list[QuizResultItem]) -> str:
    results = [result_of(item.model_dump()) for item in answers]
    judged = [result for result in results if result not in {"ungraded", "voided"}]
    total, correct = len(judged), judged.count("correct")
    score_pct = round((correct / total) * 100) if total else 0
    lines = ["[Quiz Performance]"]
    for idx, item in enumerate(answers, 1):
        question = item.question.strip().replace("\n", " ")
        user_answer = (item.user_answer or "").strip() or "(blank)"
        result = results[idx - 1]
        status = _QUIZ_VERDICTS[result]
        suffix = f" ({status})"
        if result != "correct" and (item.correct_answer or "").strip():
            name = "correct" if result in {"incorrect", "partial"} else "reference answer"
            suffix = f" ({status}, {name}: {(item.correct_answer or '').strip()})"
        qid = f"[{item.question_id}] " if item.question_id else ""
        lines.append(f"{idx}. {qid}Q: {question} -> Answered: {user_answer}{suffix}")
    waiting = results.count("ungraded")
    if total:
        lines.append(f"Score: {correct}/{total} ({score_pct}%)")
    if waiting:
        lines.append(f"Not judged yet: {waiting}. These are neither right nor wrong so far.")
    return "\n".join(lines)


def _legacy_watching_media_id(preferences: dict[str, Any]) -> str:
    watching = (
        preferences.get("workspace_mode") == "immersive_watching"
        or preferences.get("capability") == "immersive_watching"
        or preferences.get("session_kind") == "immersive_watching"
    )
    if not watching:
        return ""
    candidate = str(preferences.get("timed_media_id") or "").strip().lower()
    return candidate if _LEGACY_TIMED_MEDIA_ID.fullmatch(candidate) else ""


async def _normalize_legacy_watching_session(
    store: Any,
    session: dict[str, Any],
    *,
    persist: bool,
) -> bool:
    preferences = session.get("preferences") if isinstance(session.get("preferences"), dict) else {}
    from deeptutor.video_learning.service import TimedMediaNotFound

    timed_media_id = _legacy_watching_media_id(preferences)
    if not timed_media_id:
        for message in reversed(session.get("messages") or []):
            metadata = message.get("metadata") or {}
            snapshot = metadata.get("request_snapshot") or metadata.get("requestSnapshot") or {}
            recovered = snapshot.get("timedMediaId") or snapshot.get("timed_media_id")
            candidate = _legacy_watching_media_id({**preferences, "timed_media_id": recovered})
            if candidate:
                timed_media_id = candidate
                break
    if not timed_media_id:
        normalized = {
            **preferences,
            "capability": "chat",
            "workspace_mode": "",
            "session_kind": "chat",
            "legacy_watching_unavailable": True,
        }
        session["preferences"] = normalized
        if persist:
            await store.update_session_preferences(str(session.get("id")), normalized)
        return True
    try:
        from deeptutor.video_learning.reading_migration import WatchingToReadingMigration

        migrated = await WatchingToReadingMigration().migrate(
            timed_media_id,
            session_id=str(session.get("id") or ""),
            session_title=str(session.get("title") or "Imported video conversation"),
        )
    except TimedMediaNotFound:
        normalized = {
            **preferences,
            "capability": "chat",
            "workspace_mode": "",
            "session_kind": "chat",
            "legacy_watching_unavailable": True,
        }
        normalized.pop("timed_media_viewport", None)
        session["preferences"] = normalized
        if persist:
            await store.update_session_preferences(str(session.get("id")), normalized)
        return True
    except Exception:
        logger.warning(
            "Could not migrate legacy Watching session %s to Reading",
            session.get("id"),
            exc_info=True,
        )
        return False
    normalized = {
        **preferences,
        "capability": "chat",
        "workspace_mode": "immersive_reading",
        "session_kind": "immersive_reading",
        "reading_workspace_id": migrated.reading_workspace_id,
        "reading_material_id": migrated.reading_material_id,
        # Kept as provenance and a provider-cache pointer; it is no longer routing state.
        "timed_media_id": timed_media_id,
    }
    normalized.pop("timed_media_viewport", None)
    session["preferences"] = normalized
    if persist:
        await store.update_session_preferences(str(session.get("id")), normalized)
    return True


@router.get("")
async def list_sessions(
    limit: int = Query(default=50, ge=1, le=1000),
    offset: int = Query(default=0, ge=0),
    workspace_id: str | None = Query(default=None),
    all_workspaces: bool = False,
):
    if all_workspaces:
        from deeptutor.services.workspace.navigation import session_index

        return await session_index(limit, offset)
    store = get_session_store()
    sessions = await store.list_sessions(
        limit=limit,
        offset=offset,
        **({"workspace_id": workspace_id} if workspace_id is not None else {}),
    )
    return {"sessions": sessions}


@router.get("/search")
async def search_sessions(
    q: str = Query(..., min_length=1, max_length=MAX_SEARCH_QUERY_CHARS),
    limit: int = Query(default=50, ge=1, le=MAX_SEARCH_PAGE),
    offset: int = Query(default=0, ge=0),
    all_workspaces: bool = False,
):
    """Search titles and persisted user/assistant messages for a literal term."""
    if not q.strip():
        raise HTTPException(status_code=400, detail="Search query cannot be empty")
    if all_workspaces:
        from deeptutor.services.workspace.navigation import session_index

        return await session_index(limit, offset, q)
    result = await get_session_store().search_sessions(q, limit=limit, offset=offset)
    return {
        "sessions": result["sessions"],
        "total": result["total"],
        "limit": limit,
        "offset": offset,
    }


# Cap (in characters) for a single event payload returned to the UI. RAG
# tools can attach whole KB documents to ``tool_result``/``observation``
# events; the frontend TraceSurface only needs a preview, and the LLM context
# is built from a separate content-only store, so capping here never affects
# model input.
MAX_EVENT_PAYLOAD = 1024 * 1024
_TRUNCATION_NOTICE = "\n\n[... content truncated]"
_TRUNCATABLE_EVENT_TYPES = ("tool_result", "observation")


def _redact_private_message_metadata(messages: list[dict[str, Any]]) -> None:
    """Remove provider-only state before session details cross the API."""
    _redact_provider_state_metadata(messages)


def _attach_orphaned_failed_turns(
    messages: list[dict[str, Any]], turns: list[dict[str, Any]]
) -> None:
    """Expose a failed or stopped turn beside its saved user row when no reply exists.

    Older rows have no turn id, so the first user row written during the
    turn is the safe fallback. A failed preflight with no saved user row is
    deliberately omitted rather than attached to an unrelated question.
    """
    users = [
        (index, message) for index, message in enumerate(messages) if message.get("role") == "user"
    ]
    for turn in turns:
        turn_id = str(turn.get("turn_id") or turn.get("id") or "")
        started = float(turn.get("created_at") or 0)
        finished = float(turn.get("finished_at") or turn.get("updated_at") or 0)
        match = next(
            (
                (index, message)
                for index, message in users
                if str((message.get("metadata") or {}).get("turn_id") or "") == turn_id
            ),
            None,
        )
        if match is None:
            match = next(
                (
                    (index, message)
                    for index, message in users
                    if started <= float(message.get("created_at") or 0) <= finished
                ),
                None,
            )
        if match is None:
            continue
        user_index, user = match
        next_user_index = next((index for index, _ in users if index > user_index), len(messages))
        # A subsequent retry may have answered this same user row. Its real
        # assistant bubble wins; showing an earlier failure beside it would
        # tell the learner that the answered question is still broken. Legacy
        # PocketBase rows have no parent link, so use their linear position
        # only when the parent field is absent, and only after the failure.
        if any(
            message.get("role") == "assistant"
            and (
                (
                    str(message.get("parent_message_id") or "") == str(user.get("id") or "")
                    and float(message.get("created_at") or 0) >= started
                )
                or (
                    "parent_message_id" not in message
                    and user_index < index < next_user_index
                    and float(message.get("created_at") or 0) >= finished
                )
            )
            for index, message in enumerate(messages)
        ):
            continue
        metadata = user.get("metadata")
        if not isinstance(metadata, dict):
            metadata = {}
            user["metadata"] = metadata
        previous = metadata.get("orphaned_failed_turn")
        if isinstance(previous, dict) and float(previous.get("finished_at") or 0) > finished:
            continue
        metadata["orphaned_failed_turn"] = {
            "turn_id": turn_id,
            "status": str(turn.get("status") or "failed"),
            "error": str(turn.get("error") or ""),
            "failure_code": str(turn.get("failure_code") or ""),
            "retryable": bool(turn.get("retryable")),
            "finished_at": finished,
        }


def _truncate_oversized_events(
    messages: list[dict[str, Any]], limit: int = MAX_EVENT_PAYLOAD
) -> None:
    """Cap oversized ``tool_result``/``observation`` payloads in place.

    The session store already returns each message's events as a parsed
    ``events`` list (see ``SqliteSessionStore._serialize_message``), so we
    mutate that list directly. Only the UI rendering path is affected.
    """

    def _cap(container: dict[str, Any], field: str) -> bool:
        value = container.get(field)
        if isinstance(value, str) and len(value) > limit:
            container[field] = value[:limit] + _TRUNCATION_NOTICE
            return True
        return False

    for msg in messages:
        events = msg.get("events")
        if not isinstance(events, list):
            continue
        for event in events:
            if not isinstance(event, dict) or event.get("type") not in _TRUNCATABLE_EVENT_TYPES:
                continue
            truncated = _cap(event, "content")
            tool_metadata = (event.get("metadata") or {}).get("tool_metadata")
            if isinstance(tool_metadata, dict):
                for field in ("content", "answer"):
                    truncated = _cap(tool_metadata, field) or truncated
            if truncated:
                event["_truncated"] = True


@router.get("/recycle-bin")
async def list_recycle_bin(
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
):
    store = get_session_store()
    sessions = await store.list_deleted_sessions(limit=limit, offset=offset)
    return {"sessions": sessions}


@router.post("/{session_id}/migrate-watching")
async def migrate_watching_session(session_id: str):
    from deeptutor.services.workspace.activity import workspace_writer

    @workspace_writer
    async def migrate():
        store = get_session_store()
        session = await store.get_session_with_messages(session_id)
        if session is None:
            raise HTTPException(status_code=404, detail="Session not found")
        preferences = session.get("preferences") or {}
        if any(
            preferences.get(key) == "immersive_watching"
            for key in ("capability", "workspace_mode", "session_kind")
        ):
            if not await _normalize_legacy_watching_session(store, session, persist=True):
                raise HTTPException(
                    status_code=409,
                    detail="The legacy video could not be opened in Reading. The original conversation is preserved.",
                )
        return await get_session(session_id)

    return await migrate()


def _restore_cross_session_grades(session_id: str, messages: list[dict[str, Any]]) -> None:
    """Project settled cards onto a UI response only, never onto saved history."""
    from deeptutor.learning.question_card import graded_question_card

    requests = {
        message["id"]: (message.get("metadata") or {}).get("request_snapshot")
        for message in messages
        if message.get("role") == "user" and message.get("id") is not None
    }
    targets = []
    for message in messages:
        if message.get("role") != "assistant" or message.get("session_id") != session_id:
            continue
        request = requests.get(message.get("parent_message_id"))
        if not isinstance(request, dict) or request.get("workspaceMode") != "mastery_path":
            continue
        path_id = request.get("masteryPathId")
        turn_id = (message.get("trace") or {}).get("turn_id")
        if not isinstance(path_id, str) or not path_id or not turn_id:
            continue
        for event in message.get("events") or ():
            if not isinstance(event, dict) or event.get("type") != "tool_result":
                continue
            tools = (event.get("metadata") or {}).get("tool_metadata")
            if not isinstance(tools, dict):
                continue
            for key in ("mastery_question", "mastery_grade"):
                value = tools.get(key)
                if key == "mastery_grade" and isinstance(value, dict):
                    value = value.get("result")
                qid = value.get("question_id") if isinstance(value, dict) else None
                if isinstance(qid, str) and qid:
                    targets.append(((path_id, qid, turn_id), key, tools))
    if not targets:
        return
    settled = LearningStore().graded_cards_for_session(
        session_id, [ref for ref, _, _ in targets]
    )
    for ref, key, tools in targets:
        card = settled.get(ref)
        if not card:
            continue
        if key == "mastery_grade" and card.session_id == session_id:
            if "mastery_graded_question" not in tools:
                tools["mastery_graded_question"] = graded_question_card(card.question)
        elif key == "mastery_question" and card.session_id != session_id:
            # Only close the posted question. Never import the learner's words
            # from the other conversation, its explanation or its answer key.
            verdict = card.result.get("is_correct")
            outcome = card.result.get("result")
            public = {
                "question_id": card.interaction_id,
                "is_correct": verdict if isinstance(verdict, bool) else None,
            }
            if outcome in ("correct", "incorrect", "partial", "ungraded"):
                public["result"] = outcome
            if isinstance(verdict, bool) or outcome in ("partial", "ungraded"):
                tools.setdefault("mastery_grade", {"result": public})


@router.get("/{session_id}")
async def get_session(session_id: str):
    store = get_session_store()
    session = await store.get_session_with_messages(session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="Session not found")
    _attach_orphaned_failed_turns(
        session.get("messages", []), await store.list_orphaned_failed_turns(session_id)
    )
    _redact_private_message_metadata(session.get("messages", []))
    try:
        await asyncio.to_thread(_restore_cross_session_grades, session_id, session.get("messages", []))
    except Exception:
        # A damaged old course must not prevent a chat from opening. The
        # admission guard still checks the authoritative state on submission.
        logger.warning("Could not restore historical question status", exc_info=True)
    _truncate_oversized_events(session.get("messages", []))
    return session


@router.get("/{session_id}/messages/{message_id}/events")
async def get_message_events(
    session_id: str,
    message_id: str,
    after_seq: int = Query(default=0, ge=0),
    limit: int = Query(default=500, ge=1, le=1000),
):
    store = get_session_store()
    trace = await store.get_message_trace(session_id, message_id, after_seq, limit)
    if trace is None:
        raise HTTPException(status_code=404, detail="Message not found")
    return trace


@router.get("/{session_id}/ask-hint")
async def get_session_ask_hint(session_id: str, request: Request) -> dict[str, Any]:
    """One line the user is likely to type next, for the home composer placeholder."""
    from deeptutor.services.chat_hints import get_ask_hint

    return await get_ask_hint(session_id, visible_leaf=request.headers.get("x-deepsteam-hint-leaf"))


@router.patch("/{session_id}")
async def rename_session(session_id: str, payload: SessionRenameRequest):
    store = get_session_store()
    updated = await store.update_session_title(session_id, payload.title)
    if not updated:
        raise HTTPException(status_code=404, detail="Session not found")
    # The reader keeps its own list of a collection's conversations; the
    # sidebar is where they are renamed, so the list has to hear about it.
    try:
        await asyncio.to_thread(ReadingCatalogStore().retitle_session, session_id, payload.title)
    except Exception:
        logger.exception("failed to retitle reading conversation %s", session_id)
    session = await store.get_session(session_id)
    return {"session": session}


@router.patch("/{session_id}/reply-language")
async def update_session_reply_language(session_id: str, payload: SessionReplyLanguageRequest):
    """Fix this conversation's reply language, or return to the account default."""
    store = get_session_store()
    if await store.get_session(session_id) is None:
        raise HTTPException(status_code=404, detail="Session not found")
    updated = await store.update_session_preferences(
        session_id, {"reply_language_override": payload.language}
    )
    session = await store.get_session(session_id)
    if not updated or session is None:
        raise HTTPException(status_code=404, detail="Session not found")
    return {"session": session}


@router.patch("/{session_id}/organization")
async def update_session_organization(
    session_id: str, payload: SessionOrganizationRequest, request: Request = None
):
    store = get_session_store()
    session = await store.get_session(session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="Session not found")

    updates: dict[str, Any] = {}
    fields = payload.model_fields_set
    if "workspace_id" in fields:
        from deeptutor.services.workspace import WorkspaceError, get_content_workspace_service

        workspace_id = str(payload.workspace_id or "").strip()
        if workspace_id:
            try:
                service = get_content_workspace_service()
                service.validate_chat_binding(workspace_id)
                if workspace_id == service.general_binding().workspace_id:
                    workspace_id = ""
            except WorkspaceError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
        if await store.get_active_turn(session_id) is not None:
            raise HTTPException(
                status_code=409, detail="Wait for the active turn before moving this conversation."
            )
        if (session.get("preferences") or {}).get("parent_session_id"):
            raise HTTPException(status_code=400, detail="Move the parent conversation instead.")
        from deeptutor.services.workspace.context import get_workspace_scope

        current_scope = get_workspace_scope()
        if current_scope is not None and current_scope.workspace_id != workspace_id:
            # A move changes the store. Do not silently drop other fields or
            # validate their foreign keys against the source and apply them in
            # the destination. Reject the whole request before copying data.
            if fields - {"workspace_id"}:
                raise HTTPException(
                    status_code=400,
                    detail="Move the conversation separately from other organization changes.",
                )
            from deeptutor.api.routers.workspace import _data_operation
            from deeptutor.services.workspace.session_move import move_chat

            # Upgrade this request's shared activity lease. The exclusive
            # nonblocking lease rejects any concurrent writer before copying.
            if request is not None:
                handle = getattr(request.state, "workspace_activity", None)
                if handle is not None:
                    handle.close()
                    request.state.workspace_activity = None
            try:
                moved = await _data_operation(move_chat, session_id, workspace_id)
            except WorkspaceError as exc:
                raise HTTPException(status_code=409, detail=str(exc)) from exc
            return {"session": moved}
        updates["workspace_id"] = workspace_id or None
    if "course_id" in fields:
        course_id = str(payload.course_id or "").strip()
        if course_id:
            from deeptutor.services.courses import CourseNotFoundError, get_course_service

            try:
                get_course_service().get(course_id)
            except CourseNotFoundError as exc:
                raise HTTPException(status_code=404, detail="Course not found") from exc
        updates["course_id"] = course_id
    if "parent_session_id" in fields:
        parent_id = str(payload.parent_session_id or "").strip()
        if parent_id == session_id:
            raise HTTPException(status_code=400, detail="A session cannot be its own parent")
        if parent_id:
            try:
                await validate_parent_assignment(
                    store,
                    session_id=session_id,
                    parent_session_id=parent_id,
                )
            except LookupError as exc:
                raise HTTPException(status_code=404, detail="Parent session not found") from exc
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
        updates["parent_session_id"] = parent_id
    if "session_kind" in fields:
        updates["session_kind"] = payload.session_kind or "chat"
    if "pinned" in fields:
        updates["pinned"] = bool(payload.pinned)
    if "archived" in fields:
        updates["archived"] = bool(payload.archived)

    if updates:
        await store.update_session_preferences(session_id, updates)
        cascade_updates = {
            key: updates[key] for key in ("course_id", "archived", "workspace_id") if key in updates
        }
        if cascade_updates:
            # Selected-text tutor threads stay with their source conversation.
            candidates = await list_all_sessions_snapshot(store)
            for candidate in candidates:
                prefs = candidate.get("preferences") or {}
                if str(prefs.get("parent_session_id") or "") == session_id:
                    await store.update_session_preferences(candidate["session_id"], cascade_updates)
    refreshed = await store.get_session(session_id)
    return {"session": refreshed}


@router.delete("/{session_id}")
async def delete_session(session_id: str):
    store = get_session_store()
    if await store.get_session(session_id) is None:
        raise HTTPException(status_code=404, detail="Session not found")

    # Tutor threads belong to their parent conversation. Snapshot before any
    # deletion changes pagination, and walk descendants without revisiting cycles.
    candidates = await list_all_sessions_snapshot(store)
    children: dict[str, list[str]] = {}
    for row in candidates:
        parent = str((row.get("preferences") or {}).get("parent_session_id") or "")
        children.setdefault(parent, []).append(row["session_id"])
    ordered = [session_id]
    seen = {session_id}
    for parent in ordered:
        for child in children.get(parent, []):
            if child not in seen:
                seen.add(child)
                ordered.append(child)

    list_active_turns = getattr(store, "list_active_turns", None)
    if callable(list_active_turns):
        turns = _turn_application_service()
        for target in ordered:
            for turn in await list_active_turns(target):
                if not await turns.cancel_turn_and_wait(turn["id"]):
                    raise HTTPException(
                        status_code=409,
                        detail="Active conversation turn could not be stopped before deletion",
                    )
    for target in reversed(ordered):
        if not await store.delete_session(target):
            raise HTTPException(status_code=409, detail="Unable to delete conversation")
        await _cleanup_deleted_session(target)
    return {"deleted": True, "session_id": session_id}


async def _cleanup_deleted_session(session_id: str) -> None:
    try:
        await asyncio.to_thread(LearningStore().detach_session, session_id)
    except Exception:
        logger.exception("failed to detach mastery paths for session %s", session_id)
    try:
        await get_attachment_store().delete_session(session_id)
    except Exception:
        logger.exception("failed to clean up attachments for session %s", session_id)
    try:
        await asyncio.to_thread(ReadingCatalogStore().forget_session, session_id)
    except Exception:
        logger.exception("failed to detach reading collections for session %s", session_id)


@router.post("/{session_id}/restore")
async def restore_session(session_id: str):
    store = get_session_store()
    restored = await store.restore_session(session_id)
    if not restored:
        raise HTTPException(status_code=404, detail="Session not found in recycle bin")
    refreshed = await store.get_session(session_id)
    return {"restored": True, "session": refreshed}


@router.delete("/{session_id}/purge")
async def purge_session(session_id: str):
    store = get_session_store()
    purged = await store.hard_delete_session(session_id)
    if not purged:
        raise HTTPException(status_code=404, detail="Session not found in recycle bin")
    await _cleanup_deleted_session(session_id)
    from deeptutor.services.task_board import get_task_board_store
    from deeptutor.services.workspace.context import current_workspace_id

    await asyncio.to_thread(
        get_task_board_store(migrate_legacy=False).remove_session,
        current_workspace_id(),
        session_id,
    )
    return {"purged": True, "session_id": session_id}


@router.put("/{session_id}/branch-selection")
async def update_branch_selection(session_id: str, payload: BranchSelectionRequest):
    store = get_sqlite_session_store()
    session = await store.get_session(session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="Session not found")
    updated = await store.update_session_preferences(
        session_id, {"selected_branches": dict(payload.selected_branches)}
    )
    if not updated:
        raise HTTPException(status_code=404, detail="Session not found")
    return {"selected_branches": payload.selected_branches}


@router.delete("/{session_id}/messages/{message_id}")
async def delete_turn_by_message(session_id: str, message_id: int):
    store = get_sqlite_session_store()
    result = await store.delete_turn_by_message(session_id, message_id)
    if result["was_active"]:
        raise HTTPException(
            status_code=409,
            detail="Cannot delete a message while its turn is running or waiting for input",
        )
    if not result["deleted"]:
        raise HTTPException(status_code=404, detail="Message not found")
    attachment_store = get_attachment_store()
    for aid in result["attachment_ids"]:
        try:
            await attachment_store.delete_attachment(session_id, aid)
        except Exception:
            logger.exception("failed to delete attachment %s for session %s", aid, session_id)
    return result


@router.post("/{session_id}/quiz-results")
async def record_quiz_results(session_id: str, payload: QuizResultsRequest):
    if not payload.answers:
        raise HTTPException(status_code=400, detail="Quiz results are required")
    store = get_sqlite_session_store()
    content = _format_quiz_results_message(payload.answers)
    notebook_count = await store.record_quiz_results(
        session_id, payload.turn_id, [item.model_dump() for item in payload.answers], content
    )
    if notebook_count is None:
        raise HTTPException(status_code=404, detail="Session or quiz turn not found")
    return {
        "recorded": True,
        "session_id": session_id,
        "answer_count": len(payload.answers),
        "notebook_count": notebook_count,
        "content": content,
    }
