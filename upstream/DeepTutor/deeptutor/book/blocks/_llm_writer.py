"""
Shared LLM helper for text-flavoured block generators.

Avoids subclassing BaseAgent for these tiny calls; instead uses
``deeptutor.services.llm.complete`` directly with a sane default config.
"""

from __future__ import annotations

from collections.abc import Callable
import json
from typing import Any

from deeptutor.services.llm import (
    clean_thinking_tags,
    get_llm_config,
    get_token_limit_kwargs,
)
from deeptutor.services.llm import (
    complete as llm_complete,
)
from deeptutor.services.llm import (
    stream as llm_stream,
)
from deeptutor.services.llm.reasoning_params import RETRY_REASONING_EFFORT
from deeptutor.services.llm.structured_retry import json_payload_is_usable
from deeptutor.services.llm.types import StreamOutcome
from deeptutor.services.prompt.language import append_language_directive
from deeptutor.utils.json_parser import parse_json_response
from deeptutor.utils.model_replies import unfenced

# Room for a model that thinks before it writes, also when it was asked not to.
# How long a text gets is said in the prompt; a limit near that length only
# leaves such a model without a single visible word.
_REPLY_TOKEN_FLOOR = 2600


async def llm_text(
    *,
    user_prompt: str,
    system_prompt: str,
    max_tokens: int = 1200,
    temperature: float = 0.4,
    response_format: dict[str, Any] | None = None,
    language: str | None = None,
    reasoning_effort: str | None = None,
    outcome: StreamOutcome | None = None,
) -> str:
    """Run an LLM completion for a Book block / agent.

    Pass ``language`` (the book's chosen language code, e.g. ``"zh"`` or
    ``"en"``) and the helper appends a strict language directive to the
    system prompt. This is the single chokepoint that prevents the LLM from
    drifting between languages when prompts contain English token names,
    JSON keys, or non-matching source material.
    """
    if language:
        system_prompt = append_language_directive(system_prompt, language)

    config = get_llm_config()
    model = config.model
    binding = getattr(config, "binding", None) or "openai"
    kwargs: dict[str, Any] = {"temperature": temperature}
    kwargs.update(get_token_limit_kwargs(model, max_tokens))
    if response_format:
        kwargs["response_format"] = response_format
    if reasoning_effort is not None:
        kwargs["reasoning_effort"] = reasoning_effort
    call_kwargs = {
        "prompt": user_prompt,
        "system_prompt": system_prompt,
        "model": model,
        "api_key": config.api_key,
        "base_url": config.base_url,
        "api_version": getattr(config, "api_version", None),
        "binding": binding,
        **kwargs,
    }
    if outcome is None:
        response = await llm_complete(**call_kwargs)
    else:
        chunks = [chunk async for chunk in llm_stream(**call_kwargs, outcome=outcome)]
        response = "".join(chunks)
    return clean_thinking_tags(response, binding, model).strip()


async def llm_prose(
    *,
    user_prompt: str,
    system_prompt: str,
    max_tokens: int,
    temperature: float,
    language: str,
) -> str:
    """One finished text for the reader.

    An empty reply, or one that stopped at the output limit or with the
    connection, is asked for once more with twice the room. The cut-off text is
    kept only when the second reply is no better: half a sentence is a poor
    page, an empty one is worse.
    """
    budget = max(max_tokens, _REPLY_TOKEN_FLOOR)
    kept = ""
    for tokens in (budget, budget * 2):
        outcome = StreamOutcome()
        try:
            text = unfenced(
                await llm_text(
                    user_prompt=user_prompt,
                    system_prompt=system_prompt,
                    max_tokens=tokens,
                    temperature=temperature,
                    language=language,
                    reasoning_effort="none",
                    outcome=outcome,
                )
            )
        except Exception:
            if kept:
                return kept
            raise
        if text and not outcome.unfinished:
            return text
        kept = max(kept, text, key=len)
    if not kept and outcome.error is not None:
        raise outcome.error
    return kept


def _normalize_json_payload(data: Any, expected_key: str | None = None) -> dict[str, Any]:
    """Normalize common LLM JSON shapes into an object for block generators."""
    if isinstance(data, dict):
        if expected_key and not data.get(expected_key):
            # {"flashcards": [...]} where {"cards": [...]} was asked for, or the
            # whole answer one level down: {"data": {"cards": [...]}}.
            inner = [value for value in data.values() if isinstance(value, dict)]
            if len(inner) == 1 and inner[0].get(expected_key):
                return inner[0]
            lists = [value for value in data.values() if isinstance(value, list) and value]
            if len(lists) == 1:
                return {**data, expected_key: lists[0]}
        return data

    if isinstance(data, list):
        if expected_key:
            if len(data) == 1 and isinstance(data[0], dict) and expected_key in data[0]:
                return data[0]
            return {expected_key: data}
        if len(data) == 1 and isinstance(data[0], dict):
            return data[0]

    return {}


def _strip_thinking_preamble(text: str) -> str:
    """Strip model thinking/reasoning preamble before JSON output.

    Some local/Qwen models output reasoning text (e.g. "Here's a thinking
    process:...") even when ``response_format`` is ``json_object``.  The
    reasoning text often contains backtick-quoted JSON templates with `{`
    characters, so finding the *first* ``{`` is wrong.  Instead we find the
    **last** ``{`` in the response — the actual JSON output comes after the
    thinking text, and a top-level JSON object starts with its opening brace.
    """
    if not text:
        return text
    if "{" not in text:
        # No JSON object present (refusal / plain prose) — return as-is so the
        # caller's json-repair fallback can decide, instead of raising here.
        return text
    # Find the last '{' — that's where the actual JSON object starts
    brace = text.rindex("{")
    if brace > 0:
        candidate = text[brace:]
        # Quick check: can json.loads parse it?
        try:
            json.loads(candidate)
            return candidate  # Valid JSON -> use it
        except (json.JSONDecodeError, ValueError):
            pass  # Not valid JSON, fall through to original approach
    # Fallback: try the first '{' with the thinking-heuristic check
    brace = text.index("{")
    if brace > 0:
        before = text[:brace].strip()
        if (
            not before
            or before.lower().startswith(
                ("here", "think", "let me", "ok", "okay", "i will", "first", "note", "so")
            )
            or before.rstrip(".").isdigit()
        ):
            return text[brace:]
    return text


def metadata_of(data: dict[str, Any]) -> dict[str, Any]:
    """What :func:`llm_json` has noted about an answer, for the block made of it."""
    noted = data.get("_metadata")
    return noted if isinstance(noted, dict) else {}


async def llm_json(
    *,
    user_prompt: str,
    system_prompt: str,
    max_tokens: int = 2600,
    temperature: float = 0.4,
    language: str | None = None,
    expected_key: str | None = None,
    reasoning_effort: str | None = None,
    read_text: Callable[[str], dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Run a structured JSON LLM call with robust parsing and one safe retry.

    Reasoning models can spend the whole response budget on hidden/scratchpad
    tokens and leave the visible JSON object empty. For structured book blocks
    we first honor the configured reasoning mode, then retry once with low
    reasoning effort if the provider stops at the output cap, parsing fails,
    or the expected top-level key is missing
    — the same rule the Book pipeline agents apply via
    :func:`deeptutor.services.llm.structured_retry.json_with_reasoning_retry`.

    A caller that supplies an effort of its own (book reader-facing blocks pass
    ``"none"``) keeps that value on the retry, so a round that was deliberately
    run without thinking cannot silently re-enable it. The retry has twice the
    room, because a reply that ended at the limit would end there again.

    ``read_text`` reads a reply that holds no usable JSON at all.

    Also strips thinking/reasoning preamble text (common with local models)
    before JSON parsing.
    """

    async def _once(reasoning_effort: str | None, room: int = 1) -> dict[str, Any]:
        outcome = StreamOutcome()
        raw = await llm_text(
            user_prompt=user_prompt,
            system_prompt=system_prompt,
            max_tokens=max(max_tokens, _REPLY_TOKEN_FLOOR) * room,
            temperature=temperature,
            language=language,
            reasoning_effort=reasoning_effort,
            outcome=outcome,
        )
        if outcome.unfinished:
            return {}
        # First pass: strip thinking preamble (Qwen outputs thinking text
        # even with json_object format), then let parse_json_response handle
        # what remains via its json-repair fallback.
        cleaned = _strip_thinking_preamble(raw)
        parsed = parse_json_response(cleaned, fallback={})
        # Second pass: if stripping failed, feed the raw response to
        # parse_json_response — json-repair may extract JSON from mixed text.
        payload = _normalize_json_payload(
            parsed or parse_json_response(raw, fallback={}), expected_key=expected_key
        )
        if read_text is not None and not json_payload_is_usable(payload, expected_key):
            return read_text(raw) or payload
        return payload

    data = await _once(reasoning_effort)
    if json_payload_is_usable(data, expected_key):
        return data

    retry_effort = RETRY_REASONING_EFFORT if reasoning_effort is None else reasoning_effort
    retry_data = await _once(retry_effort, room=2)
    if json_payload_is_usable(retry_data, expected_key):
        retry_data.setdefault("_metadata", {})["reasoning_retry"] = retry_effort
        return retry_data
    return data or retry_data


__all__ = ["llm_json", "llm_prose", "llm_text", "metadata_of"]
