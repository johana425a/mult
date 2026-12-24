"""Anthropic provider — direct SDK integration for Claude models.

Handles message format conversion (OpenAI -> Anthropic Messages API),
prompt caching, extended thinking, tool calls, and streaming. What each model
accepts is in ``services/llm/anthropic_models.py`` (ADR 0082).
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
import logging
import re
import secrets
import string
from typing import Any

from deeptutor.services.llm.anthropic_models import claude_output, claude_rules
from deeptutor.services.llm.provider_core.base import (
    LLMProvider,
    LLMResponse,
    ToolCallRequest,
    check_end,
    until_silent,
)
from deeptutor.services.llm.provider_core.tool_arguments import load_tool_arguments
from deeptutor.services.llm.request_limits import create_within_limits, with_thinking_blocks
from deeptutor.services.session.provider_response_state import (
    normalize_provider_response_state,
)

logger = logging.getLogger(__name__)

_ALNUM = string.ascii_letters + string.digits
_API_HOST = "api.anthropic.com"
_IMAGE_TYPES = frozenset({"image/jpeg", "image/png", "image/gif", "image/webp"})
#: Lets Anthropic have another Claude answer what a safety check declines.
#: Questions about viruses and toxins set that check off now and then.
_STAND_IN = {"betas": ["server-side-fallback-2026-07-01"], "fallbacks": "default"}
#: A refusal of how the request was put, not of what it asks.
_SETTING_REFUSED = re.compile(
    r"extra inputs|not permitted|unknown|unsupported|not supported|unexpected value"
    r"|signature|thinking|effort|output_config|anthropic-beta|fallbacks",
    re.IGNORECASE,
)


def _writes(event: Any) -> bool:
    """Whether more of the same follows at once.

    A summary of the thoughts comes in pieces with long pauses. Newer models
    send an empty piece every second meanwhile, and only those can be relied on.
    """
    delta = getattr(event, "delta", None)
    return getattr(event, "type", "") == "content_block_delta" and not (
        getattr(delta, "type", "") == "thinking_delta" and getattr(delta, "thinking", "")
    )


def _tool_id(name: Any) -> str:
    """The name of a call in the letters that this format takes; Kimi writes ``functions.read:0``."""
    return re.sub(r"[^a-zA-Z0-9_-]", "_", str(name or ""))


def _gen_tool_id() -> str:
    return "toolu_" + "".join(secrets.choice(_ALNUM) for _ in range(22))


class AnthropicProvider(LLMProvider):
    """LLM provider using the native Anthropic SDK for Claude models."""

    def __init__(
        self,
        api_key: str | None = None,
        api_base: str | None = None,
        default_model: str = "claude-sonnet-4-20250514",
        extra_headers: dict[str, str] | None = None,
        supports_prompt_caching: bool = True,
    ):
        super().__init__(api_key, api_base)
        self.default_model = default_model
        self.extra_headers = extra_headers or {}
        self._supports_prompt_caching = supports_prompt_caching

        from anthropic import AsyncAnthropic

        from deeptutor.services.llm.utils import sanitize_url

        client_kw: dict[str, Any] = {"max_retries": 0}
        if api_key:
            client_kw["api_key"] = api_key
        if api_base:
            # The Anthropic SDK always appends its own `/v1/...` path. A base_url
            # ending in `/v1` (as shown in Anthropic's REST docs and commonly
            # entered by users) would therefore become `/v1/v1/messages` and
            # 404 with a not_found_error. Strip a trailing `/v1` so the SDK can
            # add its own.
            base = sanitize_url(api_base).rstrip("/")
            if base.endswith("/v1"):
                base = base[: -len("/v1")]
            client_kw["base_url"] = base
        if extra_headers:
            client_kw["default_headers"] = extra_headers
        # DeepSteam: Claude is reached through the Harness Host like the others.
        import anthropic

        from integration.host_transport import sdk_http_client

        if http_client := sdk_http_client(anthropic):
            client_kw["http_client"] = http_client
        self._client = AsyncAnthropic(**client_kw)

    @staticmethod
    def _strip_prefix(model: str) -> str:
        if model.startswith("anthropic/"):
            return model[len("anthropic/") :]
        return model

    # ------------------------------------------------------------------
    # Message conversion: OpenAI chat format -> Anthropic Messages API
    # ------------------------------------------------------------------

    def _convert_messages(
        self,
        messages: list[dict[str, Any]],
        unsigned: bool = False,
    ) -> tuple[str | list[dict[str, Any]], list[dict[str, Any]]]:
        """Return ``(system, anthropic_messages)``.

        Claude takes one system prompt, in front. What the app says to the
        model later on goes into the learner's turn, marked as such.
        ``unsigned``: the model takes its thoughts back without a signature.
        """
        system: list[dict[str, Any]] = []
        raw: list[dict[str, Any]] = []

        for msg in messages:
            role = msg.get("role", "")
            content = msg.get("content")

            if role in {"system", "developer"}:
                blocks = self._text_blocks(content)
                if not raw:
                    system.extend(blocks)
                elif blocks:
                    note = "\n".join(str(block.get("text") or "") for block in blocks)
                    text = f"<system_note>\n{note}\n</system_note>"
                    raw.append({"role": "user", "content": [{"type": "text", "text": text}]})
                continue

            if role == "tool":
                block = self._tool_result_block(msg)
                if raw and raw[-1]["role"] == "user":
                    prev_c = raw[-1]["content"]
                    if isinstance(prev_c, list):
                        prev_c.append(block)
                    else:
                        raw[-1]["content"] = [
                            {"type": "text", "text": prev_c or ""},
                            block,
                        ]
                else:
                    raw.append({"role": "user", "content": [block]})
                continue

            if role == "assistant":
                raw.append({"role": "assistant", "content": self._assistant_blocks(msg, unsigned)})
                continue

            if role == "user":
                raw.append(
                    {
                        "role": "user",
                        "content": self._convert_user_content(content),
                    }
                )
                continue

        merged = self._merge_consecutive(raw)
        # A conversation starts and ends with the learner's side. One that was
        # shortened, or cut off in the middle of an answer, may not.
        if merged and merged[0]["role"] == "assistant":
            merged.insert(0, {"role": "user", "content": "(The conversation goes on.)"})
        if merged and merged[-1]["role"] == "assistant":
            text = "Go on exactly where your last message stopped."
            merged.append({"role": "user", "content": text})
        only = system[0] if len(system) == 1 else {}
        return (only["text"] if set(only) == {"type", "text"} else system or ""), merged

    @staticmethod
    def _text_blocks(content: Any) -> list[dict[str, Any]]:
        if isinstance(content, str) or content is None:
            return [{"type": "text", "text": content}] if (content or "").strip() else []
        if not isinstance(content, list):
            return [{"type": "text", "text": str(content)}]
        return [
            item if isinstance(item, dict) else {"type": "text", "text": str(item)}
            for item in content
        ]

    def _tool_result_block(self, msg: dict[str, Any]) -> dict[str, Any]:
        content = msg.get("content")
        block: dict[str, Any] = {
            "type": "tool_result",
            "tool_use_id": _tool_id(msg.get("tool_call_id")),
        }
        if isinstance(content, list):
            block["content"] = self._convert_user_content(content)
        else:
            block["content"] = str(content) if content else ""
        return block

    @staticmethod
    def _replayable_thinking_blocks(msg: dict[str, Any]) -> list[dict[str, Any]]:
        """The signed thinking blocks to replay for this assistant turn.

        A round still inside the current turn's working set carries them on the
        message itself. A round rebuilt from history carries them in the
        provider-private state instead, which is where they are persisted —
        so read that as the fallback, through the same validation used to
        store it.
        """
        direct = msg.get("thinking_blocks")
        if isinstance(direct, list) and direct:
            return direct
        state = normalize_provider_response_state(msg.get("_provider_response_state"))
        if state is None:
            return []
        blocks = state.get("thinking_blocks")
        return blocks if isinstance(blocks, list) else []

    @staticmethod
    def _assistant_blocks(msg: dict[str, Any], unsigned: bool = False) -> list[dict[str, Any]]:
        blocks: list[dict[str, Any]] = []
        content = msg.get("content")

        for tb in AnthropicProvider._replayable_thinking_blocks(msg):
            if isinstance(tb, dict) and tb.get("type") == "thinking":
                blocks.append(
                    {
                        "type": "thinking",
                        "thinking": tb.get("thinking", ""),
                        "signature": tb.get("signature", ""),
                    }
                )
        thought = msg.get("reasoning_content")
        if unsigned and not blocks and isinstance(thought, str) and thought.strip():
            blocks.append({"type": "thinking", "thinking": thought})

        # A text of blanks only, as some models send before a tool call, is refused.
        blocks.extend(
            block
            for block in AnthropicProvider._text_blocks(content)
            if block.get("type") != "text" or str(block.get("text") or "").strip()
        )

        for tc in msg.get("tool_calls") or []:
            if not isinstance(tc, dict):
                continue
            func = tc.get("function", {})
            args = func.get("arguments", "{}")
            if isinstance(args, str):
                args = load_tool_arguments(args)
            blocks.append(
                {
                    "type": "tool_use",
                    "id": _tool_id(tc.get("id")) or _gen_tool_id(),
                    "name": func.get("name", ""),
                    "input": args,
                }
            )

        return blocks or [{"type": "text", "text": "(empty)"}]

    def _convert_user_content(self, content: Any) -> Any:
        if isinstance(content, str) or content is None:
            return content or "(empty)"
        if not isinstance(content, list):
            return str(content)

        result: list[dict[str, Any]] = []
        for item in content:
            if not isinstance(item, dict):
                result.append({"type": "text", "text": str(item)})
                continue
            if item.get("type") == "image_url":
                converted = self._convert_image_block(item)
                if converted:
                    result.append(converted)
                continue
            result.append(item)
        return result or "(empty)"

    @staticmethod
    def _convert_image_block(block: dict[str, Any]) -> dict[str, Any] | None:
        url = (block.get("image_url") or {}).get("url", "")
        if not url:
            return None
        m = re.match(r"data:([\w.+/-]+);base64,(.+)", url, re.DOTALL)
        if m:
            media_type = m.group(1).lower().replace("image/jpg", "image/jpeg")
            if media_type not in _IMAGE_TYPES:
                return {"type": "text", "text": f"[A picture that Claude cannot read: {media_type}]"}
            return {
                "type": "image",
                "source": {"type": "base64", "media_type": media_type, "data": m.group(2)},
            }
        return {
            "type": "image",
            "source": {"type": "url", "url": url},
        }

    @staticmethod
    def _merge_consecutive(msgs: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Anthropic requires alternating user/assistant roles."""
        merged: list[dict[str, Any]] = []
        for msg in msgs:
            if merged and merged[-1]["role"] == msg["role"]:
                prev_c = merged[-1]["content"]
                cur_c = msg["content"]
                if isinstance(prev_c, str):
                    prev_c = [{"type": "text", "text": prev_c}]
                if isinstance(cur_c, str):
                    cur_c = [{"type": "text", "text": cur_c}]
                if isinstance(cur_c, list):
                    prev_c.extend(cur_c)
                merged[-1]["content"] = prev_c
            else:
                merged.append(msg)
        return merged

    # ------------------------------------------------------------------
    # Tool definition conversion
    # ------------------------------------------------------------------

    @staticmethod
    def _convert_tools(tools: list[dict[str, Any]] | None) -> list[dict[str, Any]] | None:
        if not tools:
            return None
        result = []
        for tool in tools:
            func = tool.get("function", tool)
            entry: dict[str, Any] = {
                "name": func.get("name", ""),
                "input_schema": func.get("parameters", {"type": "object", "properties": {}}),
            }
            desc = func.get("description")
            if desc:
                entry["description"] = desc
            if "cache_control" in tool:
                entry["cache_control"] = tool["cache_control"]
            result.append(entry)
        return result

    @staticmethod
    def _convert_tool_choice(
        tool_choice: str | dict[str, Any] | None,
        can_force: bool = True,
    ) -> dict[str, Any]:
        if tool_choice == "none":
            return {"type": "none"}
        if not can_force or tool_choice is None or tool_choice == "auto":
            return {"type": "auto"}
        if tool_choice == "required":
            return {"type": "any"}
        if isinstance(tool_choice, dict):
            name = tool_choice.get("function", {}).get("name")
            if name:
                return {"type": "tool", "name": name}
        return {"type": "auto"}

    # ------------------------------------------------------------------
    # Prompt caching
    # ------------------------------------------------------------------

    @classmethod
    def _apply_cache_control(
        cls,
        system: str | list[dict[str, Any]],
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None,
    ) -> tuple[str | list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]] | None]:
        marker = {"type": "ephemeral"}
        # Anthropic rejects a request with more than 4 cache_control breakpoints.
        # Budget them across system + message + tools instead of marking each
        # section independently, which could reach 5+ once enough tools are
        # registered (system + message + 3 tool markers at 11-15 tools).
        budget = 4

        if isinstance(system, str) and system:
            system = [{"type": "text", "text": system, "cache_control": marker}]
            budget -= 1
        elif isinstance(system, list) and system:
            system = list(system)
            system[-1] = {**system[-1], "cache_control": marker}
            budget -= 1

        new_msgs = list(messages)
        if new_msgs:
            m = new_msgs[-1]
            c = m.get("content")
            if isinstance(c, str) and c:
                new_msgs[-1] = {
                    **m,
                    "content": [{"type": "text", "text": c, "cache_control": marker}],
                }
                budget -= 1
            elif (
                isinstance(c, list)
                and c
                and c[-1].get("type") not in {"thinking", "redacted_thinking"}
            ):
                nc = list(c)
                nc[-1] = {**nc[-1], "cache_control": marker}
                new_msgs[-1] = {**m, "content": nc}
                budget -= 1

        new_tools = tools
        if tools and budget > 0:
            new_tools = list(tools)
            for idx in cls._tool_cache_marker_indices(new_tools)[:budget]:
                new_tools[idx] = {**new_tools[idx], "cache_control": marker}

        return system, new_msgs, new_tools

    # ------------------------------------------------------------------
    # Build API kwargs
    # ------------------------------------------------------------------

    def _build_kwargs(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None,
        model: str | None,
        max_tokens: int,
        temperature: float,
        reasoning_effort: str | None,
        tool_choice: str | dict[str, Any] | None,
    ) -> dict[str, Any]:
        model_name = self._strip_prefix(model or self.default_model)
        rules = claude_rules(model_name)
        # Claude refuses a thought without its signature. DeepSeek, Kimi and
        # others behind such an address refuse an answer without its thought.
        system, anthropic_msgs = self._convert_messages(
            self._sanitize_empty_content(messages), unsigned=rules is None
        )
        anthropic_tools = self._convert_tools(tools)

        if self._supports_prompt_caching:
            system, anthropic_msgs, anthropic_tools = self._apply_cache_control(
                system,
                anthropic_msgs,
                anthropic_tools,
            )

        output = claude_output(model_name, reasoning_effort, max_tokens)
        thinking = (output.get("thinking") or {}).get("type")
        if rules and thinking == "enabled" and self._answers_a_tool_without_thinking(anthropic_msgs):
            # With a token budget, Claude wants a tool's result to follow the
            # thinking that asked for it, and the Harness hands none back.
            output = claude_output(model_name, "none", max_tokens)
            thinking = None
        thinks = thinking in {"enabled", "adaptive"}

        kwargs: dict[str, Any] = {"model": model_name, "messages": anthropic_msgs, **output}
        if system:
            kwargs["system"] = system
        if rules is None or rules.temperature:
            kwargs["extra_body"] = {"temperature": 1.0 if thinks else min(1.0, temperature)}

        if anthropic_tools:
            kwargs["tools"] = anthropic_tools
            can_force = not thinks and (rules is None or rules.forced_tools)
            kwargs["tool_choice"] = self._convert_tool_choice(tool_choice, can_force)

        if self.extra_headers:
            kwargs["extra_headers"] = self.extra_headers

        return kwargs

    @staticmethod
    def _answers_a_tool_without_thinking(messages: list[dict[str, Any]]) -> bool:
        if len(messages) < 2 or not isinstance(messages[-1]["content"], list):
            return False
        asked = messages[-2]["content"]
        return any(block.get("type") == "tool_result" for block in messages[-1]["content"]) and (
            not isinstance(asked, list) or asked[0].get("type") != "thinking"
        )

    @staticmethod
    def _add_settings(kwargs: dict[str, Any], extra: dict[str, Any]) -> None:
        """Take over the settings of an OpenAI request that Claude has as well.

        The SDK raises on a name that it does not know, so the rest is left out.
        """
        rules = claude_rules(kwargs["model"])
        body = dict(extra.get("extra_body") or {})
        if rules is None or rules.temperature:
            body.update({key: extra[key] for key in ("top_p", "top_k") if extra.get(key) is not None})
        if body:
            kwargs["extra_body"] = {**kwargs.get("extra_body", {}), **body}
        stop = extra.get("stop") or extra.get("stop_sequences") or []
        stop = [text for text in ([stop] if isinstance(stop, str) else stop) if str(text).strip()]
        if stop:
            kwargs["stop_sequences"] = stop
        if extra.get("parallel_tool_calls") is False and kwargs.get("tools"):
            if kwargs["tool_choice"]["type"] != "none":
                kwargs["tool_choice"] = {
                    **kwargs["tool_choice"],
                    "disable_parallel_tool_use": True,
                }
        for key in ("metadata", "service_tier", "timeout", "extra_headers"):
            if extra.get(key) is not None:
                kwargs[key] = extra[key]

    # ------------------------------------------------------------------
    # Response parsing
    # ------------------------------------------------------------------

    @staticmethod
    def _parse_response(response: Any) -> LLMResponse:
        content_parts: list[str] = []
        tool_calls: list[ToolCallRequest] = []
        thinking_blocks: list[dict[str, Any]] = []

        for block in response.content:
            if block.type == "text":
                content_parts.append(block.text)
            elif block.type == "tool_use":
                tool_calls.append(
                    ToolCallRequest(
                        id=block.id,
                        name=block.name,
                        arguments=block.input if isinstance(block.input, dict) else {},
                    )
                )
            elif block.type == "fallback":
                # Another model went on from here; the thinking before it is not its own.
                thinking_blocks.clear()
            elif block.type == "thinking":
                thinking_blocks.append(
                    {
                        "type": "thinking",
                        "thinking": block.thinking,
                        "signature": getattr(block, "signature", ""),
                    }
                )

        stop_reason = response.stop_reason or "end_turn"
        if stop_reason == "refusal":
            category = getattr(getattr(response, "stop_details", None), "category", None)
            return LLMResponse(
                content="Error: invalid request: the model's safety check declined it "
                f"({category or 'no category given'})",
                finish_reason="error",
            )
        stop_map = {
            "tool_use": "tool_calls",
            "end_turn": "stop",
            "stop_sequence": "stop",
            "max_tokens": "length",
            "model_context_window_exceeded": "length",
        }
        finish_reason = stop_map.get(stop_reason, stop_reason)
        if stop_reason != "tool_use":
            # The answer was cut off while it wrote a tool call; what is there
            # of its arguments reads like a complete one.
            tool_calls = []

        usage: dict[str, int] = {}
        if response.usage:
            input_tokens = response.usage.input_tokens
            cache_creation = getattr(response.usage, "cache_creation_input_tokens", 0) or 0
            cache_read = getattr(response.usage, "cache_read_input_tokens", 0) or 0
            total_prompt = input_tokens + cache_creation + cache_read
            usage = {
                "prompt_tokens": total_prompt,
                "cache_read_input_tokens": cache_read,
                "cache_creation_input_tokens": cache_creation,
                "completion_tokens": response.usage.output_tokens,
                "total_tokens": total_prompt + response.usage.output_tokens,
            }

        return LLMResponse(
            content="".join(content_parts) or None,
            tool_calls=tool_calls,
            finish_reason=finish_reason,
            usage=usage,
            # ``thinking_blocks`` keeps the signed blocks this provider needs
            # to replay; ``reasoning_content`` is the plain text every
            # provider-agnostic consumer reads, including the trace. Without
            # it a non-streaming call reported no reasoning at all.
            reasoning_content="\n".join(
                str(block.get("thinking") or "") for block in thinking_blocks
            ).strip()
            or None,
            thinking_blocks=thinking_blocks or None,
        )

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    async def chat(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        model: str | None = None,
        max_tokens: int = 4096,
        temperature: float = 0.7,
        reasoning_effort: str | None = None,
        tool_choice: str | dict[str, Any] | None = None,
        **extra_kwargs: Any,
    ) -> LLMResponse:
        # A stream has no limit on how long an answer may take to write.
        return await self.chat_stream(
            messages,
            tools,
            model,
            max_tokens,
            temperature,
            reasoning_effort,
            tool_choice,
            **extra_kwargs,
        )

    async def chat_stream(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        model: str | None = None,
        max_tokens: int = 4096,
        temperature: float = 0.7,
        reasoning_effort: str | None = None,
        tool_choice: str | dict[str, Any] | None = None,
        on_content_delta: Callable[[str], Awaitable[None]] | None = None,
        on_reasoning_delta: Callable[[str], Awaitable[None]] | None = None,
        **extra_kwargs: Any,
    ) -> LLMResponse:
        kwargs = self._build_kwargs(
            messages,
            tools,
            model,
            max_tokens,
            temperature,
            reasoning_effort,
            tool_choice,
        )
        self._add_settings(kwargs, extra_kwargs)
        rules = claude_rules(kwargs["model"])
        if (
            rules is not None
            and rules.stand_in
            and self._client.base_url.host == _API_HOST
            and (kwargs.get("thinking") or {}).get("type") != "between_tools"
        ):
            kwargs.update(_STAND_IN)

        async def send(**request: Any) -> Any:
            return await self._stream(request, on_content_delta, on_reasoning_delta)

        limits = {"route": self.api_base or "", "with_thoughts": with_thinking_blocks}
        try:
            try:
                response = await create_within_limits(send, kwargs, **limits)
            except Exception as exc:
                plain = self._without_settings(kwargs)
                if (
                    getattr(exc, "status_code", None) != 400
                    or plain == kwargs
                    or not _SETTING_REFUSED.search(str(exc))
                ):
                    raise
                # A 400 comes before any output. An address that is not
                # Anthropic's own may lack a setting, and thinking that is
                # handed back is refused once the conversation before it changed.
                logger.warning("Claude refused a setting; sending the request without: %s", exc)
                response = await create_within_limits(send, plain, **limits)
            return self._parse_response(response)
        except asyncio.TimeoutError:
            return LLMResponse(
                content="Error calling LLM: stream stalled",
                finish_reason="error",
            )
        except Exception as e:
            return self._handle_error(e)

    @staticmethod
    def _without_settings(kwargs: dict[str, Any]) -> dict[str, Any]:
        """The same request with nothing in it that a model could do without."""
        dropped = {"thinking", "output_config", *_STAND_IN}
        plain = {key: value for key, value in kwargs.items() if key not in dropped}
        plain["messages"] = [
            {
                **message,
                "content": [b for b in message["content"] if b.get("type") != "thinking"]
                or "(empty)",
            }
            if message["role"] == "assistant" and isinstance(message["content"], list)
            else message
            for message in kwargs["messages"]
        ]
        return plain

    async def _stream(
        self,
        kwargs: dict[str, Any],
        on_content_delta: Callable[[str], Awaitable[None]] | None,
        on_reasoning_delta: Callable[[str], Awaitable[None]] | None,
    ) -> Any:
        """Send one request, pass its text on as it comes and return the message.

        The raw events are read, not ``text_stream``: that has text blocks
        only, and the reasoning is what a reader most wants to watch arrive.
        """
        messages = self._client.beta.messages if "betas" in kwargs else self._client.messages
        thoughts = 0
        async with messages.stream(**kwargs) as stream:
            async for event in until_silent(stream, _writes):
                kind = getattr(event, "type", "")
                block = getattr(event, "content_block", None)
                if kind == "content_block_start" and on_reasoning_delta:
                    if block.type == "thinking" and thoughts:
                        thoughts = -1
                    elif block.type == "fallback":
                        other = getattr(getattr(block, "to", None), "model", None) or "another model"
                        await on_reasoning_delta(f"\n\n[{other} went on with this answer: the "
                                                 f"safety check of {kwargs['model']} had declined.]\n\n")
                if kind != "content_block_delta":
                    continue
                delta = event.delta
                if delta.type == "text_delta" and on_content_delta and delta.text:
                    await on_content_delta(delta.text)
                elif delta.type == "thinking_delta" and on_reasoning_delta and delta.thinking:
                    # The next thought starts a new paragraph.
                    await on_reasoning_delta(("\n\n" if thoughts < 0 else "") + delta.thinking)
                    thoughts = 1
            message = await stream.get_final_message()
        check_end(self.api_base or "", kwargs["model"], message.stop_reason is not None)
        return message

    def get_default_model(self) -> str:
        return self.default_model
