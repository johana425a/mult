"""Convert Chat Completions messages/tools to Responses API format."""

from __future__ import annotations

from collections.abc import Mapping
import json
from typing import Any

from deeptutor.services.llm.openai_models import openai_output_limit, rules_go_into_input
from deeptutor.services.session.provider_response_state import (
    normalize_provider_response_state,
)

_CHAT_TOKEN_LIMIT_ALIASES = ("max_completion_tokens", "max_tokens")
# Settings without a counterpart in the Responses protocol.
_CHAT_ONLY_SETTINGS = frozenset(
    {"stop", "seed", "n", "frequency_penalty", "presence_penalty", "logit_bias", "stream_options"}
)


def convert_messages(messages: list[dict[str, Any]]) -> tuple[str, list[dict[str, Any]]]:
    """Convert Chat Completions messages to ``(instructions, input items)``.

    Every rule in front of the conversation goes into the instructions, in
    order. What the app says to the model later on keeps its place.
    """
    rules: list[str] = []
    input_items: list[dict[str, Any]] = []

    for idx, msg in enumerate(messages):
        role = msg.get("role")
        content = msg.get("content")

        if role in {"system", "developer"}:
            text = _plain_text(content)
            if text and input_items:
                input_items.append(
                    {"role": "developer", "content": [{"type": "input_text", "text": text}]}
                )
            elif text:
                rules.append(text)
            continue

        if role == "user":
            input_items.append(convert_user_message(content))
            continue

        if role == "assistant":
            state = normalize_provider_response_state(msg.get("_provider_response_state"))
            state_items = state.get("responses_output_items") if state is not None else None
            if not isinstance(state_items, list):
                legacy_state = normalize_provider_response_state(
                    {"responses_output_items": msg.get("_responses_output_items")}
                )
                state_items = (
                    legacy_state.get("responses_output_items") if legacy_state is not None else None
                )
            if isinstance(state_items, list) and state_items:
                input_items.extend(dict(item) for item in state_items if isinstance(item, dict))
                continue
            if isinstance(content, str) and content:
                input_items.append(
                    {
                        "type": "message",
                        "role": "assistant",
                        "content": [{"type": "output_text", "text": content}],
                        "status": "completed",
                        "id": f"msg_{idx}",
                    }
                )
            for place, tool_call in enumerate(msg.get("tool_calls", []) or []):
                fn = tool_call.get("function") or {}
                call_id, item_id = split_tool_call_id(tool_call.get("id"))
                # DeepSteam: OpenAI refuses two items with one id, and another model's calls bring none.
                own = f"{idx}_{place}" if place else str(idx)
                input_items.append(
                    {
                        "type": "function_call",
                        "id": item_id or f"fc_{own}",
                        "call_id": call_id or f"call_{own}",
                        "name": fn.get("name"),
                        "arguments": fn.get("arguments") or "{}",
                    }
                )
            continue

        if role == "tool":
            call_id, _ = split_tool_call_id(msg.get("tool_call_id"))
            output_text = (
                content if isinstance(content, str) else json.dumps(content, ensure_ascii=False)
            )
            input_items.append(
                {"type": "function_call_output", "call_id": call_id, "output": output_text}
            )

    return "\n\n".join(rules), input_items


def conversation_body(messages: list[dict[str, Any]], model: str | None) -> dict[str, Any]:
    """The ``instructions`` and ``input`` of a request to *model*."""
    instructions, input_items = convert_messages(messages)
    if instructions and rules_go_into_input(model):
        rules = {"role": "developer", "content": [{"type": "input_text", "text": instructions}]}
        return {"instructions": None, "input": [rules, *input_items]}
    return {"instructions": instructions or None, "input": input_items}


def _plain_text(content: Any) -> str:
    """The text of a message that is a string or a list of text parts."""
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        return ""
    return "\n".join(
        part["text"]
        for part in content
        if isinstance(part, dict) and isinstance(part.get("text"), str) and part["text"]
    )


def convert_user_message(content: Any) -> dict[str, Any]:
    """Convert user message content to Responses API blocks."""
    if isinstance(content, str):
        return {"role": "user", "content": [{"type": "input_text", "text": content}]}
    if isinstance(content, list):
        converted: list[dict[str, Any]] = []
        for item in content:
            if not isinstance(item, dict):
                continue
            if item.get("type") == "text":
                converted.append({"type": "input_text", "text": item.get("text", "")})
            elif item.get("type") == "image_url":
                url = (item.get("image_url") or {}).get("url")
                if url:
                    converted.append({"type": "input_image", "image_url": url, "detail": "auto"})
        if converted:
            return {"role": "user", "content": converted}
    return {"role": "user", "content": [{"type": "input_text", "text": ""}]}


def convert_tools(
    tools: list[dict[str, Any]],
    *,
    native_web_search: bool = False,
) -> list[dict[str, Any]]:
    """Convert OpenAI function calling schemas to Responses API tools.

    With ``native_web_search=True`` (providers whose Responses API performs
    web searches server-side, e.g. DeepSeek), DeepTutor's ``web_search``
    function tool is declared as the provider's native ``{"type":
    "web_search"}`` tool instead of a function schema: the server runs the
    search mid-generation and the response carries ``web_search_call`` items
    with ``url_citation`` annotations rather than a function call.
    """
    converted: list[dict[str, Any]] = []
    for tool in tools:
        fn = (tool.get("function") or {}) if tool.get("type") == "function" else tool
        name = fn.get("name")
        if not name:
            continue
        if native_web_search and name == "web_search":
            converted.append({"type": "web_search"})
            continue
        params = fn.get("parameters") or {}
        converted.append(
            {
                "type": "function",
                "name": name,
                "description": fn.get("description") or "",
                "parameters": params if isinstance(params, dict) else {},
            }
        )
    return converted


def convert_tool_choice(tool_choice: Any) -> Any:
    """Convert an OpenAI function-calling ``tool_choice`` for the Responses API.

    The two endpoints name a forced tool differently. Chat Completions nests
    it — ``{"type": "function", "function": {"name": "ask_user"}}`` — while the
    Responses API puts the name at the top level. Sending the nested shape to a
    Responses endpoint is rejected outright ("tool_choice: missing field
    `name`"), which killed every Ask Questions turn on a Responses-wire
    provider: that mode forces ``ask_user`` on its first round, so the whole
    capability failed before the model was ever called.

    Mode strings (``"auto"``, ``"none"``, ``"required"``) and shapes that
    already name the tool at the top level pass through unchanged, as does
    anything else — a hosted-tool choice is the provider's to validate, not
    ours to guess at.
    """
    if not isinstance(tool_choice, dict):
        return tool_choice
    if tool_choice.get("type") != "function":
        return tool_choice
    if tool_choice.get("name"):
        return tool_choice
    name = (tool_choice.get("function") or {}).get("name")
    return {"type": "function", "name": name} if name else tool_choice


def split_tool_call_id(tool_call_id: Any) -> tuple[str, str | None]:
    """Split a compound call_id|item_id tool id."""
    if isinstance(tool_call_id, str) and tool_call_id:
        if "|" in tool_call_id:
            call_id, item_id = tool_call_id.split("|", 1)
            return call_id, item_id or None
        return tool_call_id, None
    return "call_0", None


def adapt_chat_kwargs_to_responses(extra_kwargs: Mapping[str, Any]) -> dict[str, Any]:
    """Translate Chat Completions kwargs to Responses API equivalents.

    Callers building requests for the Chat Completions endpoint may pass
    ``max_completion_tokens`` for newer OpenAI models (o1/o3/gpt-4o/gpt-5.x)
    or ``max_tokens`` for older chat models. The Responses API does not accept
    either name and uses ``max_output_tokens`` instead, so the OpenAI SDK raises
    ``TypeError`` from ``responses.create`` before any HTTP request leaves the
    client. See DeepTutor#437.

    Drops keys with ``None`` values to match the existing merge filter, and
    only applies the alias when the caller did not already set the Responses
    name explicitly.
    """
    result = {
        key: value
        for key, value in extra_kwargs.items()
        if value is not None
        and key not in _CHAT_TOKEN_LIMIT_ALIASES
        and key not in _CHAT_ONLY_SETTINGS
    }
    if "max_output_tokens" in result:
        return result

    for key in _CHAT_TOKEN_LIMIT_ALIASES:
        value = extra_kwargs.get(key)
        if value is not None:
            result["max_output_tokens"] = value
            break
    return result


def add_chat_settings(body: dict[str, Any], extra_kwargs: Mapping[str, Any]) -> None:
    """Put the Chat Completions settings of a caller into a Responses request.

    ``response_format`` is called ``text.format`` there. The SDK refuses a name
    it does not know before anything is sent.
    """
    settings = adapt_chat_kwargs_to_responses(extra_kwargs)
    if "max_output_tokens" in settings and extra_kwargs.get("max_output_tokens") is None:
        # The chat name of the limit means the answer. What the model thinks
        # comes on top of it, as in the limit that the body was built with.
        settings["max_output_tokens"] = openai_output_limit(
            body.get("model"),
            (body.get("reasoning") or {}).get("effort"),
            settings["max_output_tokens"],
        )
    answer_format = settings.pop("response_format", None)
    body.update(settings)
    if not answer_format:
        return
    body["text"] = {
        **(body.get("text") or {}),
        "format": {
            "type": answer_format.get("type"),
            **(answer_format.get("json_schema") or {}),
        },
    }
    if answer_format.get("type") == "json_object":
        # The service refuses this format unless the input itself, not only the
        # instructions, contains the word JSON.
        note = {"type": "input_text", "text": "Answer with one JSON object."}
        body["input"] = [{"role": "developer", "content": [note]}, *body["input"]]


def without_answer_format(body: Mapping[str, Any]) -> dict[str, Any] | None:
    """The same request in free text, or None when it did not ask for a format."""
    text = body.get("text") or {}
    if "format" not in text:
        return None
    rest = {key: value for key, value in text.items() if key != "format"}
    result = {key: value for key, value in body.items() if key != "text"}
    return {**result, "text": rest} if rest else result
