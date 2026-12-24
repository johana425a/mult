"""Shared runtime helpers used by every mode.

These keep the per-mode files focused on algorithm, not plumbing:

* Prompt loading (en/zh, cached).
* SSE event emission (``_emit``).
* Document load + atomic write.
* LLM call wrapper: what the model answered, or why it did not.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import logging
from pathlib import Path
from typing import Any, Awaitable, Callable, TypeVar

import yaml

from deeptutor.services.file_io import atomic_write_text as _atomic_write
from deeptutor.services.llm import clean_thinking_tags
from deeptutor.services.llm import complete as llm_complete
from deeptutor.services.llm import stream as llm_stream
from deeptutor.services.llm.reasoning_params import RETRY_REASONING_EFFORT, WAITED_FOR_RETRIES
from deeptutor.services.llm.types import StreamOutcome
from deeptutor.services.memory import paths
from deeptutor.services.memory.consolidator.parse import items_of
from deeptutor.services.memory.document import Document, parse, serialize

logger = logging.getLogger(__name__)

OnEvent = Callable[[dict[str, Any]], Awaitable[None]]
Outcome = TypeVar("Outcome")

_PROMPTS_DIR = Path(__file__).parent.parent / "prompts"
_PROMPT_CACHE: dict[tuple[str, str], dict[str, str]] = {}


_META_CACHE: dict[str, dict[str, Any]] = {}


def load_prompt(name: str, language: str) -> dict[str, str]:
    """Load and cache one prompt YAML by name + language (en/zh)."""
    lang = _lang_code(language)
    key = (lang, name)
    cached = _PROMPT_CACHE.get(key)
    if cached is not None:
        return cached
    path = _PROMPTS_DIR / lang / f"{name}.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    if not isinstance(data, dict) or "system" not in data or "user" not in data:
        raise RuntimeError(f"prompt {path} missing 'system'/'user' keys")
    _PROMPT_CACHE[key] = {"system": data["system"], "user": data["user"]}
    return _PROMPT_CACHE[key]


def load_focus_meta(language: str) -> dict[str, Any]:
    """Load the per-surface / per-slot focus + sections map for a language."""
    lang = _lang_code(language)
    cached = _META_CACHE.get(lang)
    if cached is not None:
        return cached
    path = _PROMPTS_DIR / lang / "_meta.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    _META_CACHE[lang] = data
    return data


def surface_focus(language: str, surface: str) -> tuple[str, list[str]]:
    meta = load_focus_meta(language).get("surfaces", {}).get(surface) or {}
    return meta.get("focus", ""), list(meta.get("sections", []) or [])


def slot_focus(language: str, slot: str) -> tuple[str, list[str]]:
    meta = load_focus_meta(language).get("slots", {}).get(slot) or {}
    return meta.get("focus", ""), list(meta.get("sections", []) or [])


def _lang_code(language: str) -> str:
    return "zh" if (language or "").lower().startswith("zh") else "en"


async def emit(on_event: OnEvent | None, event: dict[str, Any]) -> None:
    if on_event is None:
        return
    try:
        await on_event(event)
    except Exception:
        logger.debug("consolidator: on_event consumer raised", exc_info=True)


class ModelDidNotAnswer(RuntimeError):
    """The model could not be reached. Its text is a sentence the page translates."""


async def ask_for_items(
    key: str, *, on_event: OnEvent | None = None, turn: int | None = None, **call: Any
) -> str | None:
    """Ask for ``{key: [...]}`` and return the reply that holds it.

    A reasoning model can spend the whole budget thinking and answer nothing,
    or half a list. It is asked once more with less thinking (the rule of
    ``services/llm/structured_retry.py``). ``None`` means neither reply can be
    read, which is not the same as an empty list: "nothing to remember".
    """
    for effort in (None, RETRY_REASONING_EFFORT):
        raw = await call_llm(on_event=on_event, turn=turn, reasoning_effort=effort, **call)
        if items_of(raw, key) is not None:
            return raw
    await emit(on_event, {"stage": "no_answer", "turn": turn})
    return None


async def call_llm(
    *,
    system_prompt: str,
    user_prompt: str,
    temperature: float = 0.2,
    max_tokens: int = 1500,
    on_event: OnEvent | None = None,
    turn: int | None = None,
    chunk_index: int | None = None,
    label: str | None = None,
    reasoning_effort: str | None = None,
) -> str:
    """Single LLM call. Returns the raw text body; "" when it was cut off.

    Raises :class:`ModelDidNotAnswer` when the model cannot be reached. An
    empty reply would read as "nothing to remember here", and the records of
    that part would count as read although nobody read them.

    The model is the one of the *active* LLM config: the work itself names the
    one the learner has picked (``consolidator/runs.py``). Emits ``llm_io_start`` / ``llm_io_end`` events for the
    workbench trace.
    """
    from deeptutor.services.llm import get_llm_config

    model_label = get_llm_config().model or None
    if on_event is not None:
        await on_event(
            {
                "stage": "llm_io_start",
                "turn": turn,
                "chunk_index": chunk_index,
                "label": label,
                "system_prompt": system_prompt,
                "user_prompt": user_prompt,
                "model": model_label,
            }
        )
    response_parts: list[str] = []
    in_think_block = False
    options: dict[str, Any] = {"max_retries": WAITED_FOR_RETRIES}
    if reasoning_effort is not None:
        options["reasoning_effort"] = reasoning_effort
    outcome = StreamOutcome()
    try:
        async for delta in llm_stream(
            prompt=user_prompt,
            system_prompt=system_prompt,
            temperature=temperature,
            max_tokens=max_tokens,
            stream_coalesce_chars=64,
            stream_coalesce_seconds=0.05,
            outcome=outcome,
            **options,
        ):
            if not delta:
                continue
            response_parts.append(delta)
            visible_delta, in_think_block = _strip_thinking_delta(delta, in_think_block)
            if on_event is not None:
                if visible_delta:
                    await on_event(
                        {
                            "stage": "llm_io_delta",
                            "turn": turn,
                            "chunk_index": chunk_index,
                            "label": label,
                            "delta": visible_delta,
                            "model": model_label,
                        }
                    )
        if outcome.error is not None:
            raise outcome.error
        response = clean_thinking_tags("".join(response_parts))
        if on_event is not None:
            await on_event(
                {
                    "stage": "llm_io_end",
                    "turn": turn,
                    "chunk_index": chunk_index,
                    "label": label,
                    "response": response,
                    "error": None,
                    "model": model_label,
                }
            )
        return "" if outcome.truncated else response
    except Exception as exc:  # noqa: BLE001
        # Some providers still do not implement streaming. Fall back to the
        # non-streaming path so memory jobs remain usable.
        logger.warning("consolidator streaming LLM call failed; falling back: %s", exc)
        try:
            response = await llm_complete(
                prompt=user_prompt,
                system_prompt=system_prompt,
                temperature=temperature,
                max_tokens=max_tokens,
                **options,
            )
            response = clean_thinking_tags(response)
            if on_event is not None:
                await on_event(
                    {
                        "stage": "llm_io_delta",
                        "turn": turn,
                        "chunk_index": chunk_index,
                        "label": label,
                        "delta": response,
                        "model": model_label,
                    }
                )
                await on_event(
                    {
                        "stage": "llm_io_end",
                        "turn": turn,
                        "chunk_index": chunk_index,
                        "label": label,
                        "response": response,
                        "error": None,
                        "model": model_label,
                    }
                )
            return response
        except Exception as fallback_exc:  # noqa: BLE001
            logger.warning("consolidator LLM call failed: %s", fallback_exc)
            if on_event is not None:
                await on_event(
                    {
                        "stage": "llm_io_end",
                        "turn": turn,
                        "chunk_index": chunk_index,
                        "label": label,
                        "response": "",
                        "error": str(fallback_exc),
                        "model": model_label,
                    }
                )
            from integration.model_failures import failure_details

            raise ModelDidNotAnswer(failure_details(fallback_exc)["message"]) from fallback_exc


def doc_path(layer: str, key: str) -> Path:
    if layer == "L2":
        return paths.l2_file(key)  # type: ignore[arg-type]
    if layer == "L3":
        return paths.l3_file(key)  # type: ignore[arg-type]
    raise ValueError(f"unknown layer {layer!r}")


def default_title(layer: str, key: str) -> str:
    if layer == "L2":
        return f"{key} memory"
    return {
        "recent": "Recent summary",
        "profile": "User profile",
        "scope": "Knowledge scope",
        "preferences": "Preferences",
    }.get(key, f"{key} memory")


def load_doc(layer: str, key: str) -> Document:
    path = doc_path(layer, key)
    if not path.exists():
        return Document(title=default_title(layer, key))
    return parse(path.read_text(encoding="utf-8"))


async def _write_whole(path: Path, text: str) -> None:
    """A stop that comes meanwhile takes effect at the next request to the model.

    Until then the caller notes what it has read. Otherwise the document would
    hold facts of records that count as not read, and get them a second time.
    """
    writing = asyncio.ensure_future(asyncio.to_thread(_atomic_write, path, text))
    stopped = False
    while not writing.done():
        try:
            await asyncio.shield(writing)
        except asyncio.CancelledError:
            stopped = True
    writing.result()
    if stopped and (task := asyncio.current_task()):
        task.cancel()


async def change_doc(
    layer: str,
    key: str,
    change: Callable[[Document], tuple[Document, bool, Outcome]],
    *,
    on_event: OnEvent | None = None,
    turn: int | None = None,
    label: str | None = None,
    action: str = "write",
) -> Outcome:
    """Change the document as it is at this moment, and register one undo checkpoint.

    A pass takes minutes, and the learner can edit the same document meanwhile.
    So nothing is written from a copy that was read before the model was asked:
    *change* gets the current document and returns the new one, whether there is
    anything to write, and what the caller wants to know.
    """
    from deeptutor.services.memory.consolidator.runs import push_undo_checkpoint
    from deeptutor.services.memory.store import get_memory_store

    path = doc_path(layer, key)
    async with get_memory_store().writing(path):
        existed = path.exists()
        previous = path.read_text(encoding="utf-8") if existed else ""
        doc = parse(previous) if existed else Document(title=default_title(layer, key))
        doc, changed, outcome = change(doc)
        if not changed:
            return outcome
        path.parent.mkdir(parents=True, exist_ok=True)
        await _write_whole(path, serialize(doc))
        undo_depth = push_undo_checkpoint(
            layer=layer,
            key=key,
            path=path,
            existed=existed,
            previous_content=previous,
            action=action,
            turn=turn,
            label=label,
        )
    await emit(
        on_event,
        {
            "stage": "doc_updated",
            "layer": layer,
            "key": key,
            "turn": turn,
            "label": label,
            "action": action,
            "undo_depth": undo_depth,
        },
    )
    return outcome


def _strip_thinking_delta(delta: str, in_block: bool) -> tuple[str, bool]:
    """Remove streamed <think> blocks before they reach the workbench UI."""
    out: list[str] = []
    text = delta
    while text:
        lower = text.lower()
        if in_block:
            close_at = lower.find("</think>")
            close_len = len("</think>")
            alt_close = lower.find("</thinking>")
            if alt_close != -1 and (close_at == -1 or alt_close < close_at):
                close_at = alt_close
                close_len = len("</thinking>")
            if close_at == -1:
                return "".join(out), True
            text = text[close_at + close_len :]
            in_block = False
            continue

        open_at = lower.find("<think>")
        open_len = len("<think>")
        alt_open = lower.find("<thinking>")
        if alt_open != -1 and (open_at == -1 or alt_open < open_at):
            open_at = alt_open
            open_len = len("<thinking>")
        if open_at == -1:
            out.append(text)
            break
        out.append(text[:open_at])
        text = text[open_at + open_len :]
        in_block = True
    return "".join(out), in_block


def today_iso() -> str:
    return datetime.now(tz=timezone.utc).date().isoformat()


__all__ = [
    "OnEvent",
    "ModelDidNotAnswer",
    "ask_for_items",
    "call_llm",
    "change_doc",
    "default_title",
    "doc_path",
    "emit",
    "load_doc",
    "load_focus_meta",
    "load_prompt",
    "slot_focus",
    "surface_focus",
    "today_iso",
]
