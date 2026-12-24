"""Authenticated transport for schema-driven Immersive Reading extensions."""

from __future__ import annotations

import asyncio
import inspect
import logging
import re
from typing import Any
from uuid import uuid4

from fastapi import APIRouter, HTTPException, Response, status
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from deeptutor.learning.storage import LearningStore
from deeptutor.multi_user.learning_access import (
    allowed_reading_extensions,
    assert_learning_material,
)
from deeptutor.reading import ReadingStore
from deeptutor.reading._grounding import grounding_context, selection_range
from deeptutor.reading.extensions import (
    MAX_VISIBLE_TEXT_CHARS,
    ReadingContext,
    ReadingExtensionResult,
    get_reading_extension_registry,
)
from deeptutor.utils.model_replies import letters
from deeptutor.reading.page_words import spoken_text, without_pictures
from deeptutor.services.llm.exceptions import LLMError
from deeptutor.services.llm.patience import LEARNER_WAITS_S, while_it_writes
from deeptutor.services.voice import VoiceProviderError, synthesize_speech
from deeptutor.services.voice.audio import _parse_pcm_content_type, _pcm16_to_wav
from integration.model_failures import failure_details

logger = logging.getLogger(__name__)

router = APIRouter()
# Quiz / translation / vocabulary all call an LLM, and a timeout used to
# circuit-break the extension for the rest of the process.
#: Without a sign of life of the model, or in all for an extension that asks none.
ACTION_TIMEOUT_S = LEARNER_WAITS_S


def _unavailable_detail(
    code: str,
    *,
    reason: str = "",
    message: str = "This reading action is temporarily unavailable.",
) -> dict[str, Any]:
    """What went wrong; ``code`` is one the page has a sentence for
    (web/lib/reading-notes.ts)."""
    detail: dict[str, Any] = {
        "code": code,
        "message": message,
        "recoverable": True,
    }
    if reason:
        detail["reason"] = reason[:500]
    return detail


def _without_text() -> HTTPException:
    return HTTPException(
        status_code=422,
        detail={
            "code": "reading_page_without_text",
            "message": "This page has no text to work with.",
        },
    )


class ActionPayload(BaseModel):
    locator: int = Field(ge=1)
    selection: str = Field(default="", max_length=10_000)
    locale: str = Field(default="en", max_length=32)


class ReadAloudAudioPayload(BaseModel):
    locator: int = Field(ge=1)


class QuizAnswerItem(BaseModel):
    model_config = ConfigDict(extra="ignore")

    question_id: str = Field(min_length=1)
    selected_index: int = Field(ge=0)


class QuizAnswersPayload(BaseModel):
    model_config = ConfigDict(extra="ignore")

    locator: int = Field(ge=1)
    source_anchor: str = Field(default="", max_length=2_000)
    section_title: str = Field(default="", max_length=500)
    session_id: str = ""
    turn_id: str = ""
    submission_id: str = Field(default="", max_length=200)
    answers: list[QuizAnswerItem] = Field(min_length=1)


def _normal(value: str) -> str:
    return re.sub(r"\s+", " ", value).strip()


def _verified_selection(candidate: str, unit_text: str) -> str:
    value = _normal(candidate)
    if not value:
        return ""
    unit = _normal(unit_text)
    if value in unit:
        return value
    # A PDF's text layer and its extracted text disagree about where the
    # breaks go: margin line numbers the extractor put on their own lines
    # ("Language\n1\nModels") reach the browser glued to the word before them
    # ("Language1 Models"). A page out of a Word file or a web page is shown
    # without the marks its text carries ("**Km**"), and a PDF may join letters
    # ("ﬁ") that the reader's copy keeps apart. None of that is content, so
    # match without it, and hand the extension the material's own spelling.
    for spelled in (_without_spaces, letters):
        compact, positions = spelled(unit)
        needle, _ = spelled(value)
        found = compact.find(needle) if needle else -1
        if found >= 0:
            return unit[positions[found] : positions[found + len(needle) - 1] + 1]
    # The browser copied other letters than the page shows: "mg" for "μg" (ADR 0103).
    place = selection_range(unit, value)
    return unit[slice(*place)] if place else ""


def _without_spaces(value: str) -> tuple[str, list[int]]:
    places = [index for index, character in enumerate(value) if not character.isspace()]
    return "".join(value[index] for index in places), places


def _discard_late_worker_result(worker: asyncio.Future) -> None:
    """Retrieve abandoned worker failures and close unconsumed coroutines."""
    if worker.cancelled():
        return
    try:
        value = worker.result()
        if inspect.iscoroutine(value):
            value.close()
    except Exception:
        logger.exception("Reading extension worker failed after its request ended")


def _record_reading_activity(
    material_id: str,
    *,
    extension_id: str,
    action: str,
    locator: int,
    result_type: str,
) -> None:
    LearningStore().record_reading_activity(
        material_id,
        extension_id=extension_id,
        action=action,
        locator=locator,
        result_type=result_type,
    )


@router.get("/extensions")
async def list_extensions() -> list[dict[str, Any]]:
    return await asyncio.to_thread(_list_extensions)


def _list_extensions() -> list[dict[str, Any]]:
    allowed = allowed_reading_extensions()
    return [
        extension.manifest.model_dump()
        for extension in get_reading_extension_registry().all()
        if allowed is None or extension.manifest.id in allowed
    ]


@router.post("/materials/{material_id}/read-aloud")
async def read_material_aloud(material_id: str, payload: ReadAloudAudioPayload) -> Response:
    """Synthesize one assigned material unit with the active server voice."""
    try:
        assert_learning_material(material_id)
    except PermissionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc

    allowed = allowed_reading_extensions()
    if allowed is not None and "read_aloud" not in allowed:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="This reading extension is not allowed."
        )

    extension = get_reading_extension_registry().get("read_aloud")
    if extension is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Reading extension not found."
        )

    try:
        # The first look at a page of a PDF reads it, which takes seconds.
        page = await asyncio.to_thread(ReadingStore().unit_text, material_id, payload.locator)
    except Exception as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    text = spoken_text(page)
    if not text:
        raise _without_text()

    try:
        audio, content_type = await synthesize_speech(text)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except VoiceProviderError as exc:
        logger.warning("Reading TTS provider error for %s: %s", material_id, exc)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="The speech provider is unavailable. Browser speech will be used instead.",
        ) from exc

    pcm_info = _parse_pcm_content_type(content_type)
    if pcm_info:
        sample_rate, channels = pcm_info
        audio = _pcm16_to_wav(audio, sample_rate=sample_rate, channels=channels)
        content_type = "audio/wav"
    return Response(content=audio, media_type=content_type, headers={"Cache-Control": "no-store"})


@router.post("/materials/{material_id}/extensions/{extension_id}/actions/{action}")
async def run_extension_action(
    material_id: str,
    extension_id: str,
    action: str,
    payload: ActionPayload,
) -> dict[str, Any]:
    try:
        assert_learning_material(material_id)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc

    allowed = allowed_reading_extensions()
    if allowed is not None and extension_id not in allowed:
        raise HTTPException(status_code=403, detail="This reading extension is not allowed.")

    registry = get_reading_extension_registry()
    extension = registry.get(extension_id)
    if extension is None:
        raise HTTPException(status_code=404, detail="Reading extension not found.")
    declared_action = next((row for row in extension.manifest.actions if row.id == action), None)
    if declared_action is None:
        raise HTTPException(status_code=404, detail="Reading extension action not found.")
    store = ReadingStore()
    try:
        unit_text = await asyncio.to_thread(store.unit_text, material_id, payload.locator)
        position = await asyncio.to_thread(store.position, material_id)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    # A scan keeps the names of its pictures; a model asked about those would
    # make up the page they stand for.
    unit_text = without_pictures(unit_text)
    if not unit_text:
        raise _without_text()
    selection = _verified_selection(payload.selection, unit_text)
    if "selection" in declared_action.requires and not selection:
        raise HTTPException(status_code=400, detail="Select text from the visible unit first.")
    try:
        context = ReadingContext(
            material_id=material_id,
            locator=payload.locator,
            source_anchor=(position.source_anchor if position.locator == payload.locator else ""),
            locale=payload.locale,
            selection=selection,
            # A longer unit gives the part around the selection, or its beginning.
            visible_text=grounding_context(unit_text, selection, max_chars=MAX_VISIBLE_TEXT_CHARS),
        )
    except ValidationError as exc:
        raise HTTPException(
            status_code=422,
            detail="This reading unit is too large for the extension protocol.",
        ) from exc
    # Sync plugins run on a private worker we cannot kill; a timeout must
    # open the circuit so later clicks do not queue behind the stuck call.
    # Async plugins (quiz, translation, …) are cancelled with the request,
    # so a slow LLM must not disable the button for the rest of the process.
    run = extension.run_action
    sync_plugin = not inspect.iscoroutinefunction(run)
    if not registry.begin_action(extension_id, circuit_break=sync_plugin):
        raise HTTPException(
            status_code=503,
            detail=_unavailable_detail("reading_action_busy", reason="busy_or_circuit_open"),
        )
    # Only a still-running worker needs the circuit kept open (#1448).
    # Async cancellation finishes before the reservation is released, including
    # sync handlers that return an awaitable after their worker has finished.
    worker: asyncio.Future | None = None
    try:
        async with while_it_writes(ACTION_TIMEOUT_S):
            handler = extension.run_action
            if inspect.iscoroutinefunction(handler):
                value = await handler(action, context)
            else:
                worker = asyncio.get_running_loop().run_in_executor(
                    registry.executor_for(extension_id), handler, action, context
                )
                value = await asyncio.shield(worker)
            if inspect.isawaitable(value):
                value = await value
        result = (
            value
            if isinstance(value, ReadingExtensionResult)
            else ReadingExtensionResult.model_validate(value)
        )
        if result.type not in extension.manifest.result_types:
            raise ValueError(f"Extension returned undeclared result type {result.type!r}.")
        dumped = result.model_dump()
        quiz_payload = dumped.get("payload")
        if dumped.get("type") == "quiz" and isinstance(quiz_payload, dict):
            await _persist_reading_quiz_pending(material_id, payload.locator, quiz_payload)
            quiz_payload["questions"] = [
                _public_quiz_question(question) for question in quiz_payload["questions"]
            ]
    except TimeoutError as exc:
        logger.warning("Reading extension %s action %s timed out", extension_id, action)
        raise HTTPException(
            status_code=503,
            detail=_unavailable_detail("reading_action_timed_out", reason="timed_out"),
        ) from exc
    except LLMError as exc:
        logger.warning(
            "Reading extension %s action %s failed via language model: %s",
            extension_id,
            action,
            exc,
        )
        raise HTTPException(
            status_code=503,
            detail=_unavailable_detail(
                "reading_action_model",
                reason=str(exc),
                message=str(failure_details(exc)["message"]),
            ),
        ) from exc
    except Exception as exc:
        logger.exception("Reading extension %s action %s failed", extension_id, action)
        raise HTTPException(
            status_code=503,
            detail=_unavailable_detail("reading_action_failed", reason=str(exc)),
        ) from exc
    finally:
        if worker is not None and not worker.done():
            registry.mark_timed_out(extension_id)
            worker.add_done_callback(_discard_late_worker_result)
        registry.finish_action(extension_id)

    try:
        await asyncio.to_thread(
            _record_reading_activity,
            material_id,
            extension_id=extension_id,
            action=action,
            locator=payload.locator,
            result_type=result.type,
        )
    except Exception:
        logger.exception("Reading action succeeded, but learning activity recording failed")
    return dumped


def _choice_map(choices: list[Any]) -> dict[str, str]:
    return {
        chr(65 + index): str(choice)
        for index, choice in enumerate(choices)
        if isinstance(choice, str) or choice is not None
    }


def _material_title(material_id: str) -> str:
    try:
        manifest = ReadingStore().manifest(material_id)
    except Exception:
        return ""
    return str(getattr(manifest, "title", "") or getattr(manifest, "filename", "") or "")


def _assert_quiz_extension_allowed() -> None:
    allowed = allowed_reading_extensions()
    if allowed is not None and "quiz" not in allowed:
        raise HTTPException(status_code=403, detail="This reading extension is not allowed.")


def _public_quiz_question(question: dict[str, Any]) -> dict[str, Any]:
    # The complete answer key stays in pending storage; only display fields
    # and server-computed answerability cross the browser boundary.
    choices = question["choices"]
    correct_index = question.get("correct_choice_index")
    return {
        "id": question["id"],
        "prompt": question["prompt"],
        "choices": choices,
        "can_answer": type(correct_index) is int and 0 <= correct_index < len(choices),
    }


async def _persist_reading_quiz_pending(
    material_id: str, locator: int, payload: dict[str, Any]
) -> None:
    questions = payload.get("questions")
    if not isinstance(questions, list) or not questions:
        return
    from deeptutor.services.session import get_sqlite_session_store

    # A regenerated quiz must not reuse q_1 and grade an old card against a new key.
    quiz_id = uuid4().hex
    for index, question in enumerate(questions):
        if isinstance(question, dict):
            question["id"] = f"{quiz_id}:{index}"
    await get_sqlite_session_store().put_reading_quiz_pending(material_id, locator, questions)


@router.post("/materials/{material_id}/extensions/quiz/answers")
async def submit_quiz_answers(material_id: str, payload: QuizAnswersPayload) -> dict[str, Any]:
    try:
        assert_learning_material(material_id)
        _assert_quiz_extension_allowed()
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc

    from deeptutor.learning.assessment import (
        AssessmentRecord,
        RecordAssessmentError,
        is_correct_to_result,
        record_assessment,
    )
    from deeptutor.services.session import get_sqlite_session_store

    store = get_sqlite_session_store()
    question_ids = [item.question_id.strip() for item in payload.answers]
    pending_quiz = await store.get_reading_quiz_pending(material_id, payload.locator)
    pending = {qid: pending_quiz[qid] for qid in question_ids if qid in pending_quiz}
    missing = [qid for qid in question_ids if qid not in pending]
    if missing:
        raise HTTPException(status_code=409, detail="This reading quiz has expired.")

    # Validate the entire batch before saving any answers.
    for item in payload.answers:
        question = pending[item.question_id.strip()]
        choices = question.get("choices")
        correct_index = question.get("correct_choice_index")
        if (
            not isinstance(choices, list)
            or type(correct_index) is not int
            or not 0 <= correct_index < len(choices)
        ):
            raise HTTPException(
                status_code=409, detail="This reading quiz has an invalid answer key."
            )
        if item.selected_index >= len(choices):
            raise HTTPException(status_code=422, detail="Selected answer is outside the choices.")

    session_id = payload.session_id.strip()
    section_title = payload.section_title.strip() or payload.source_anchor.strip()
    material_title = _material_title(material_id)
    if session_id:
        if await store.get_session(session_id) is None:
            raise HTTPException(status_code=404, detail="Reading session not found.")
    origin_type = "conversation" if session_id else "document_analysis"
    origin_ref = session_id or f"reading:{material_id}"
    turn_id = payload.turn_id.strip() or f"reading:{material_id}:loc:{payload.locator}"
    graded: list[dict[str, Any]] = []
    for item in payload.answers:
        question = pending[item.question_id.strip()]
        choices = question.get("choices") if isinstance(question.get("choices"), list) else []
        try:
            correct_index = int(question.get("correct_choice_index"))
        except (TypeError, ValueError):
            correct_index = -1
        is_correct = item.selected_index == correct_index
        result = is_correct_to_result(is_correct)
        options = _choice_map(choices)
        selected_text = (
            str(choices[item.selected_index]) if 0 <= item.selected_index < len(choices) else ""
        )
        correct_text = str(choices[correct_index]) if 0 <= correct_index < len(choices) else ""
        submission_id = payload.submission_id.strip()
        attempt_id = (
            f"reading:{origin_type}:{origin_ref}:{turn_id}:"
            f"{item.question_id.strip()}:{submission_id}"
            if submission_id
            else ""
        )
        try:
            await record_assessment(
                AssessmentRecord(
                    session_id=session_id,
                    origin_type=origin_type,
                    origin_ref=origin_ref,
                    turn_id=turn_id,
                    question_id=item.question_id.strip(),
                    question=str(question.get("prompt") or "Reading quiz"),
                    question_type="choice",
                    options=options,
                    user_answer=selected_text,
                    correct_answer=correct_text,
                    is_correct=is_correct,
                    result=result,
                    source="immersive_reading",
                    assessment_type="focus_check",
                    material_id=material_id,
                    material_title=material_title,
                    section_id=str(payload.locator),
                    section_title=section_title,
                    mastery_path_id=str(question.get("mastery_path_id") or ""),
                    knowledge_point_id=str(question.get("knowledge_point_id") or ""),
                    attempt_id=attempt_id,
                )
            )
        except RecordAssessmentError as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc
        graded.append(
            {
                "question_id": item.question_id.strip(),
                "is_correct": is_correct,
                "result": result,
            }
        )
    response: dict[str, Any] = {"answers": graded}
    current_question_ids = list(pending_quiz)
    best_results = await store.best_reading_quiz_results(
        material_id, payload.locator, current_question_ids
    )
    if current_question_ids and all(
        best_results.get(qid, {}).get("attempted") for qid in current_question_ids
    ):
        stars = max(1, sum(bool(best_results[qid].get("correct")) for qid in current_question_ids))
        response["reward"] = await store.upsert_reading_quiz_reward(
            material_id, payload.locator, stars
        )
    return response


@router.get("/materials/{material_id}/quiz/rewards")
async def list_quiz_rewards(material_id: str) -> dict[str, Any]:
    try:
        assert_learning_material(material_id)
        _assert_quiz_extension_allowed()
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc

    from deeptutor.services.session import get_sqlite_session_store

    rewards = await get_sqlite_session_store().list_reading_quiz_rewards(material_id)
    return {"rewards": rewards, "total_stars": sum(row["stars"] for row in rewards)}


__all__ = ["router"]
