"""Parsing helpers shared by agents that consume structured model output."""

from __future__ import annotations

from contextlib import suppress
import json
import re
from typing import Any

from deeptutor.services.llm.provider_core.tool_arguments import preserve_latex_escapes
from deeptutor.utils.latex_text import restore_latex


def extract_json_object(text: str) -> dict[str, Any]:
    """Extract the first usable JSON object, with the LaTeX in its strings intact."""
    try:
        return restore_latex(_extract_json_object(text))
    except json.JSONDecodeError:
        # DeepSteam: one unescaped ``\\sqrt`` used to discard the whole reply.
        latex = preserve_latex_escapes(text or "")
        if latex == text:
            raise
        return restore_latex(_extract_json_object(latex))


def first_json_object(text: str) -> dict[str, Any] | None:
    """The first JSON object in ``text``, whatever stands in braces before it.

    A reply often opens with a formula such as ``$V_{max}$``.
    """
    found = _decode_first_json_object(text)
    return None if found is None else restore_latex(found)


def _extract_json_object(text: str) -> dict[str, Any]:
    raw = (text or "").strip()
    if not raw:
        return {}

    # Only strip complete leading reasoning blocks; tags inside JSON strings
    # are payload data. Never fall back to JSON drafts from stripped reasoning.
    while match := re.match(r"<think\b[^>]*>.*?</think>\s*", raw, re.DOTALL | re.IGNORECASE):
        raw = raw[match.end() :]
    if re.match(r"<think\b[^>]*>", raw, re.IGNORECASE):
        raise json.JSONDecodeError("No JSON object found: unfinished reasoning block", raw, 0)

    # Preserve a complete object before looking for fenced examples in its
    # string values, including after a reasoning prelude has been removed.
    try:
        parsed = json.loads(raw)
        if isinstance(parsed, dict):
            return parsed
    except json.JSONDecodeError:
        pass

    fenced = re.findall(r"```(?:json)?\s*([\s\S]*?)\s*```", raw)
    for candidate in [*fenced, raw]:
        try:
            parsed = json.loads(candidate)
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            parsed = _decode_first_json_object(candidate)
            if parsed is not None:
                return parsed

    start = raw.find("{")
    end = raw.rfind("}")
    if start != -1 and end > start:
        snippet = raw[start : end + 1]
        try:
            return json.loads(snippet)
        except json.JSONDecodeError:
            parsed = _decode_first_json_object(snippet)
            if parsed is not None:
                return parsed

    raise json.JSONDecodeError("No JSON object found", raw, 0)


def _decode_first_json_object(text: str) -> dict[str, Any] | None:
    start = text.find("{")
    while start != -1:
        end = _after_braces(text, start)
        braces = text[start:end]
        # An unescaped formula makes the answer itself invalid. It is read with
        # the formula repaired before anything behind it can pass for it.
        for written in (braces, preserve_latex_escapes(braces)):
            with suppress(json.JSONDecodeError):
                return json.loads(written)
        # What stands inside braces that are no JSON is an example, or a part
        # of a reply that was cut off, and never the answer.
        start = text.find("{", end)
    return None


def _after_braces(text: str, start: int) -> int:
    """The place behind the brace that closes the one at ``start``, or the end."""
    depth = 0
    in_string = escaped = False
    for index in range(start, len(text)):
        char = text[index]
        if escaped:
            escaped = False
        elif char == "\\" and in_string:
            escaped = True
        elif char == '"':
            in_string = not in_string
        elif in_string:
            continue
        elif char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return index + 1
    return len(text)


__all__ = ["extract_json_object", "first_json_object"]
