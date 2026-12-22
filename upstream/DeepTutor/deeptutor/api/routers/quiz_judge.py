"""AI judge WebSocket — grades a learner's quiz answer.

Mounted on its own (without router-level HTTP auth dependencies) because
WebSocket upgrades cannot use FastAPI's HTTP dependency injection, so we
rely on ``ws_require_auth`` inside the handler — mirroring the pattern
used by ``unified_ws``.
"""

from __future__ import annotations

import asyncio
import base64 as _b64
import logging
from typing import Any

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from deeptutor.runtime.agentic.think_stream import AnswerOnly
from deeptutor.services.config import PROJECT_ROOT, load_config_with_main
from deeptutor.services.llm import stream as llm_stream
from deeptutor.services.llm.config import get_llm_config
from deeptutor.services.llm.exceptions import LLMConfigError
from deeptutor.services.llm.reasoning_params import WAITED_FOR_RETRIES
from deeptutor.services.model_selection.conversation import (
    conversation_llm_scope,
    session_llm_selection,
)
from deeptutor.services.session.turn_rejection import TurnModelRequired
from deeptutor.services.settings.interface_settings import get_response_language
from integration.model_failures import failure_details

logger = logging.getLogger(__name__)
_config = load_config_with_main("main.yaml", PROJECT_ROOT)

router = APIRouter()

# Sentences of ours, translated in web/locales/*/standalone.json.
NO_MODEL = (
    "The model of this conversation cannot be used. "
    "Choose another one and send a message with it, then ask for the judgment again."
)
CANNOT_SEE = (
    "This answer is only a picture, and the current model cannot read pictures. "
    "Type the answer, or choose a model that reads pictures."
)
PICTURE_GONE = "The picture of this answer could not be found. Add it again or type the answer."


_JUDGE_SYSTEM_PROMPTS = {
    "zh": (
        "你是一名严谨且鼓励学习者的助教，正在批改一道测验题。"
        "请基于题目、参考答案与解析，对学习者的作答给出针对性的判定与反馈。\n\n"
        "回答要求：\n"
        "- 先用一行明确结论：✅ 正确 / ⚠️ 部分正确 / ❌ 不正确，并简短点明关键判定依据。\n"
        "- 然后分条列出：哪里做对了、哪里出错或缺漏、应该如何改正。\n"
        "- 若题目本身有多种合理答案，请承认学习者的合理之处。\n"
        "- 直接以学习者的作答为对象，不要泛泛而谈。\n"
        "- 全程使用中文。"
    ),
    "en": (
        "You are a rigorous yet encouraging teaching assistant grading a learner's quiz answer. "
        "Use the question, reference answer, and explanation to deliver a targeted assessment.\n\n"
        "Requirements:\n"
        "- Open with one line that states the verdict: ✅ Correct / ⚠️ Partially correct / ❌ Incorrect, "
        "and the key reason.\n"
        "- Then list: what the learner got right, what is wrong or missing, and how to fix it.\n"
        "- If multiple reasonable answers exist, acknowledge what the learner did well.\n"
        "- Speak directly to the learner's submission — do not give a generic lecture.\n"
        "- Reply in English."
    ),
    "de": (
        "Du bist eine gründliche, aber ermutigende Lehrkraft und bewertest die Antwort "
        "einer lernenden Person auf eine Quizfrage. Stütze dich auf Frage, Musterlösung "
        "und Erklärung.\n\n"
        "Anforderungen:\n"
        "- Beginne mit einer Zeile, die das Ergebnis nennt: ✅ Richtig / ⚠️ Teilweise richtig "
        "/ ❌ Falsch, und kurz den entscheidenden Grund.\n"
        "- Liste danach auf: was richtig ist, was falsch ist oder fehlt und wie es sich verbessern lässt.\n"
        "- Wenn mehrere sinnvolle Antworten möglich sind, erkenne an, was gut gelöst ist.\n"
        "- Sprich direkt über diese Antwort, ohne allgemeinen Vortrag.\n"
        "- Antworte auf Deutsch und duze die lernende Person."
    ),
    "uk": (
        "Ти вимогливий, але доброзичливий асистент учителя, який перевіряє відповідь учня "
        "на тестове завдання. Спирайся на умову, еталонну відповідь і пояснення.\n\n"
        "Вимоги до відповіді:\n"
        "- Почни одним рядком із вердиктом: ✅ Правильно / ⚠️ Частково правильно / ❌ Неправильно "
        "і коротко назви головну підставу.\n"
        "- Далі по пунктах: що учень зробив правильно, де помилка або чого бракує, як це виправити.\n"
        "- Якщо можливі кілька слушних відповідей, визнай те, що учень зробив добре.\n"
        "- Звертайся саме до цієї відповіді, без загальних лекцій.\n"
        "- Відповідай українською."
    ),
}

# The set of languages the judge can speak IS the set of system prompts it has.
# Deriving it here means adding a language is one edit (add a prompt), not three
# — the previous ("zh", "en") literals were repeated in the whitelist, the
# fallback and the frontend, and a Ukrainian UI silently got English feedback.
SUPPORTED_JUDGE_LANGUAGES: frozenset[str] = frozenset(_JUDGE_SYSTEM_PROMPTS)


def _build_judge_user_prompt(
    *,
    language: str,
    question: str,
    question_type: str,
    options: dict | None,
    correct_answer: str,
    explanation: str,
    user_answer: str,
    image_count: int = 0,
    unseen_count: int = 0,
) -> str:
    """The question and the answer. Of its pictures, *image_count* are sent along;
    *unseen_count* are not, which the model has to know to judge fairly."""
    options_block = ""
    if options:
        try:
            options_block = "\n".join(f"  {k}. {v}" for k, v in options.items())
        except Exception:
            options_block = ""
    if language == "zh":
        parts = [
            f"题目类型：{question_type or 'unknown'}",
            f"题干：\n{question}",
        ]
        if options_block:
            parts.append(f"选项：\n{options_block}")
        if correct_answer:
            parts.append(f"参考答案：\n{correct_answer}")
        if explanation:
            parts.append(f"参考解析：\n{explanation}")
        parts.append(
            "学习者作答：\n"
            + (
                user_answer.strip()
                if user_answer and user_answer.strip()
                else "（仅提交了图片，无文字作答）"
            )
        )
        if image_count:
            count_text = (
                f"学习者另附了 {image_count} 张图片作为作答内容"
                if image_count > 1
                else "学习者另附了一张图片作为作答内容"
            )
            parts.append(f"{count_text}，请结合图片中的文字/公式/草图一并判定。")
        if unseen_count:
            parts.append(
                f"学习者还附了 {unseen_count} 张图片，但你看不到。只评判你能看到的作答："
                "结论之后先说明有图片没有看到、评判可能不完整，"
                "不要猜测图片内容，也不要把可能写在图片里的内容算作缺漏。"
            )
        parts.append("请针对该学习者的具体作答给出 AI 评判。")
    else:
        parts = [
            f"Question type: {question_type or 'unknown'}",
            f"Question:\n{question}",
        ]
        if options_block:
            parts.append(f"Options:\n{options_block}")
        if correct_answer:
            parts.append(f"Reference answer:\n{correct_answer}")
        if explanation:
            parts.append(f"Reference explanation:\n{explanation}")
        parts.append(
            "Learner's answer:\n"
            + (
                user_answer.strip()
                if user_answer and user_answer.strip()
                else "(only an image was submitted, no typed answer)"
            )
        )
        if image_count:
            if image_count > 1:
                parts.append(
                    f"The learner attached {image_count} images as part of the answer. "
                    "Read their text/formulas/sketches and factor them into the judgment."
                )
            else:
                parts.append(
                    "The learner attached an image as part of the answer. "
                    "Read its text/formulas/sketches and factor it into the judgment."
                )
        if unseen_count:
            parts.append(
                f"The learner attached {unseen_count} image(s) that you cannot see. "
                "Judge only what you can see: right after the verdict, say that pictures were "
                "not read and the judgment may be incomplete. Do not guess what they show, and "
                "do not count as missing what they may contain."
            )
        parts.append("Produce an AI judgment that addresses this learner's specific answer.")
    return "\n\n".join(parts)


def _picture_parts(image_records: list[dict[str, str]]) -> list[dict[str, Any]]:
    """The pictures of an answer as the image blocks of an OpenAI-style message.

    For ``url``-only records we resolve local AttachmentStore paths to
    base64 here (most providers can fetch external URLs themselves, but
    locally-hosted ``/files/attachments/...`` is only reachable from the
    browser). An external URL is passed through; a stored picture that is gone
    is left out, because its address means nothing to a provider.
    """
    from deeptutor.services.storage import parse_attachment_url, read_attachment

    content: list[dict[str, Any]] = []

    for record in image_records:
        b64 = record.get("base64") or ""
        url = record.get("url") or ""
        filename = record.get("filename") or "answer.png"
        mime_type = record.get("mime_type") or _guess_image_mime(filename)

        if not b64 and (data := read_attachment(url)) is not None:
            b64 = _b64.b64encode(data).decode("ascii")

        if b64:
            data_url = f"data:{mime_type};base64,{b64}"
            content.append({"type": "image_url", "image_url": {"url": data_url}})
        elif parse_attachment_url(url) is None and url:
            content.append({"type": "image_url", "image_url": {"url": url}})

    return content


def _guess_image_mime(filename: str | None) -> str:
    if not filename:
        return "image/png"
    ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    return {
        "png": "image/png",
        "jpg": "image/jpeg",
        "jpeg": "image/jpeg",
        "gif": "image/gif",
        "webp": "image/webp",
    }.get(ext, "image/png")


async def _chosen_model(session_id: Any) -> dict[str, Any] | None:
    """The model that the learner chose for the conversation of the quiz."""
    if not isinstance(session_id, str) or not session_id:
        return None
    from deeptutor.services.session import get_session_store

    return session_llm_selection(await get_session_store().get_session(session_id))


def _reads_pictures() -> bool:
    """Whether the model in scope declares, or has shown, that it reads pictures."""
    from integration.model_image_verification import require_verified_image_config

    config = get_llm_config()
    try:
        require_verified_image_config(config)
    except ValueError:
        return False
    return True


@router.websocket("/questions/judge")
async def websocket_quiz_judge(websocket: WebSocket):
    """Stream an AI judgment for a single quiz answer.

    Auth is enforced via ``ws_require_auth`` rather than a router-level
    HTTP dependency — see module docstring.

    Client → Server (initial JSON):
        {
            "question": str,
            "question_type": str,
            "options": dict | null,
            "correct_answer": str,
            "explanation": str,
            "user_answer": str,
            # New: list of image entries. Each entry has either ``base64``
            # (no ``data:`` prefix) or ``url`` (already hosted via the
            # AttachmentStore). ``user_answer_image`` (single, base64) is
            # still accepted for backward compatibility.
            "user_answer_images": [
                {"base64": str, "url": str, "filename": str, "mime_type": str},
                ...
            ] | null,
            "user_answer_image": str | null,  # legacy single-image form
            "image_filename": str | null,     # legacy filename for the above
            "language": "zh" | "en" | "de" | "uk",
            "session_id": str,  # the conversation, whose model gives the judgment
        }

    Server → Client (streaming):
        {"type": "started"}
        {"type": "text", "content": "..."}        # zero or more
        {"type": "done", "unseen_pictures": 0}    # above 0 it is no verdict
        {"type": "error", "content": "..."}
    """
    from deeptutor.api.routers.auth import ws_auth_failed, ws_require_auth
    from deeptutor.multi_user.context import reset_current_user

    user_token = await ws_require_auth(websocket)
    if user_token is ws_auth_failed:
        return

    await websocket.accept()

    async def safe_send(payload: dict[str, Any]) -> bool:
        try:
            await websocket.send_json(payload)
            return True
        except (WebSocketDisconnect, RuntimeError, ConnectionError):
            return False

    try:
        data = await websocket.receive_json()
    except WebSocketDisconnect:
        return
    except Exception as exc:
        await safe_send({"type": "error", "content": f"Invalid request: {exc}"})
        try:
            await websocket.close()
        except Exception:
            pass
        if user_token is not None:
            try:
                reset_current_user(user_token)
            except Exception:
                pass
        return

    question_text = (data.get("question") or "").strip()
    if not question_text:
        await safe_send({"type": "error", "content": "Question is required"})
        try:
            await websocket.close()
        except Exception:
            pass
        if user_token is not None:
            try:
                reset_current_user(user_token)
            except Exception:
                pass
        return

    requested_language = (data.get("language") or "").strip().lower()
    if requested_language not in SUPPORTED_JUDGE_LANGUAGES:
        requested_language = get_response_language(
            default=_config.get("system", {}).get("language", "en")
        )
        if requested_language not in SUPPORTED_JUDGE_LANGUAGES:
            requested_language = "en"

    user_answer = data.get("user_answer") or ""

    # Resolve the image set. New clients send ``user_answer_images`` (list);
    # legacy clients send the single ``user_answer_image`` + ``image_filename``
    # pair. Build a uniform list of ``{base64, url, filename, mime_type}`` so
    # the downstream multimodal-message builder doesn't care which form
    # arrived.
    raw_images = data.get("user_answer_images")
    image_records: list[dict[str, str]] = []
    if isinstance(raw_images, list):
        for entry in raw_images:
            if not isinstance(entry, dict):
                continue
            b64 = entry.get("base64") or ""
            url = entry.get("url") or ""
            if isinstance(b64, str) and b64.startswith("data:"):
                try:
                    b64 = b64.split(",", 1)[1]
                except IndexError:
                    b64 = ""
            if not b64 and not url:
                continue
            filename = entry.get("filename") or "answer.png"
            mime_type = entry.get("mime_type") or _guess_image_mime(filename)
            image_records.append(
                {
                    "base64": b64,
                    "url": url,
                    "filename": filename,
                    "mime_type": mime_type,
                }
            )
    else:
        legacy_b64 = data.get("user_answer_image") or ""
        if isinstance(legacy_b64, str) and legacy_b64.startswith("data:"):
            try:
                legacy_b64 = legacy_b64.split(",", 1)[1]
            except IndexError:
                legacy_b64 = ""
        if legacy_b64:
            legacy_filename = data.get("image_filename") or "answer.png"
            image_records.append(
                {
                    "base64": legacy_b64,
                    "url": "",
                    "filename": legacy_filename,
                    "mime_type": _guess_image_mime(legacy_filename),
                }
            )

    if not (user_answer.strip() or image_records):
        await safe_send(
            {
                "type": "error",
                "content": ("No answer to judge — submit a typed answer or attach an image."),
            }
        )
        try:
            await websocket.close()
        except Exception:
            pass
        if user_token is not None:
            try:
                reset_current_user(user_token)
            except Exception:
                pass
        return

    options_value = data.get("options") if isinstance(data.get("options"), dict) else None
    system_prompt = _JUDGE_SYSTEM_PROMPTS.get(requested_language, _JUDGE_SYSTEM_PROMPTS["en"])

    await safe_send({"type": "started"})

    async def judge() -> None:
        """Stream the judgment by the model that is in scope."""
        pictures = await asyncio.to_thread(_picture_parts, image_records)
        if not pictures and not user_answer.strip():
            await safe_send({"type": "error", "content": PICTURE_GONE})
            return
        if pictures and not _reads_pictures():
            pictures = []
            if not user_answer.strip():
                await safe_send({"type": "error", "content": CANNOT_SEE})
                return
        unseen = len(image_records) - len(pictures)
        user_prompt = _build_judge_user_prompt(
            language=requested_language,
            question=question_text,
            question_type=data.get("question_type") or "",
            options=options_value,
            correct_answer=data.get("correct_answer") or "",
            explanation=data.get("explanation") or "",
            user_answer=user_answer,
            image_count=len(pictures),
            unseen_count=unseen,
        )
        # With pictures, the full ``messages`` array goes to ``factory.stream``,
        # which forwards the content parts unchanged (the single-image
        # ``image_data`` kwarg only supports one image).
        stream_kwargs: dict[str, Any] = {}
        if pictures:
            stream_kwargs["messages"] = [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": [{"type": "text", "text": user_prompt}, *pictures]},
            ]
        answer, said = AnswerOnly(), False
        async with asyncio.timeout(2 * 60):
            async for chunk in llm_stream(
                prompt=user_prompt,
                system_prompt=system_prompt,
                max_retries=WAITED_FOR_RETRIES,
                **stream_kwargs,
            ):
                text = answer.feed(chunk or "")
                if text and not await safe_send({"type": "text", "content": text}):
                    return
                said = said or bool(text)
            if text := answer.flush():
                said = True
                await safe_send({"type": "text", "content": text})
        # Thoughts without a verdict are no verdict.
        await safe_send(
            {"type": "done", "unseen_pictures": unseen}
            if said
            else {"type": "error", "content": "AI judge failed."}
        )

    try:
        with conversation_llm_scope(await _chosen_model(data.get("session_id"))):
            await judge()
    except (TurnModelRequired, LLMConfigError):
        logger.warning("AI judge has no usable model", exc_info=True)
        await safe_send({"type": "error", "content": NO_MODEL})
    except TimeoutError:
        await safe_send({"type": "error", "content": "AI judge timed out. Please try again."})
    except WebSocketDisconnect:
        logger.debug("AI judge client disconnected mid-stream")
    except Exception as exc:
        logger.exception("AI judge stream failed")
        await safe_send({"type": "error", "content": failure_details(exc)["message"]})
    finally:
        try:
            await websocket.close()
        except Exception:
            pass
        if user_token is not None:
            try:
                reset_current_user(user_token)
            except Exception:
                pass
