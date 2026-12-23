"""Base LLM provider interface."""

from __future__ import annotations

from abc import ABC, abstractmethod
import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
import inspect
import json
import re
import time
from typing import Any

from loguru import logger

_waiting: ContextVar[Callable[[dict[str, Any]], None] | None] = ContextVar(
    "model_waiting", default=None
)


@contextmanager
def tell_model_waits(tell: Callable[[dict[str, Any]], None]) -> Iterator[None]:
    """DeepSteam: call *tell* before every wait for another attempt made inside this block.

    It gets the failure under its shared name (ADR 0101) with ``wait_seconds``,
    ``attempt`` and ``attempts``, so a page can say what it is waiting for.
    """
    token = _waiting.set(tell)
    try:
        yield
    finally:
        _waiting.reset(token)


@dataclass
class ToolCallRequest:
    """A tool call request from the LLM."""

    id: str
    name: str
    arguments: dict[str, Any]
    provider_specific_fields: dict[str, Any] | None = None
    function_provider_specific_fields: dict[str, Any] | None = None
    #: Gemini signs its thoughts here and refuses the next request without it.
    extra_content: dict[str, Any] | None = None

    def to_openai_tool_call(self) -> dict[str, Any]:
        """Serialize to an OpenAI-style tool_call payload."""
        tool_call: dict[str, Any] = {
            "id": self.id,
            "type": "function",
            "function": {
                "name": self.name,
                "arguments": json.dumps(self.arguments, ensure_ascii=False),
            },
        }
        if self.provider_specific_fields:
            tool_call["provider_specific_fields"] = self.provider_specific_fields
        if self.function_provider_specific_fields:
            tool_call["function"]["provider_specific_fields"] = (
                self.function_provider_specific_fields
            )
        return tool_call


@dataclass
class LLMResponse:
    """Response from an LLM provider."""

    content: str | None
    tool_calls: list[ToolCallRequest] = field(default_factory=list)
    finish_reason: str = "stop"
    usage: dict[str, int] = field(default_factory=dict)
    reasoning_content: str | None = None
    thinking_blocks: list[dict[str, Any]] | None = None
    provider_specific_fields: dict[str, Any] = field(default_factory=dict)
    #: DeepSteam: what went wrong, with the wait that the provider asked for.
    failure: Exception | None = field(default=None, repr=False, compare=False)

    @property
    def has_tool_calls(self) -> bool:
        """Check if response contains tool calls."""
        return len(self.tool_calls) > 0


@dataclass(frozen=True)
class GenerationSettings:
    """Default generation parameters for LLM calls."""

    temperature: float = 0.7
    max_tokens: int = 4096
    reasoning_effort: str | None = None


#: How long a stream may stay silent while the model has not begun a piece of
#: output. A model at a high strength thinks for minutes without sending
#: anything, before its first word and between two pieces, and DeepSeek keeps a
#: queued request open for up to ten minutes. The gateway tells the Harness Host
#: meanwhile that the request is alive (integration/unified_model_runtime.py).
FIRST_OUTPUT_TIMEOUT_S = 660
#: Within a piece of output, a silence this long means that the connection is dead.
STREAM_IDLE_TIMEOUT_S = 90
#: A failure that took longer than this is not repeated here: the learner has
#: already waited, and the turn decides what happens next.
RETRY_WINDOW_S = 120


async def until_silent(stream: Any, is_output: Callable[[Any], bool]) -> AsyncIterator[Any]:
    """Yield the items of a provider stream; raise ``TimeoutError`` when it stalls."""
    iterator = stream.__aiter__()
    limit = FIRST_OUTPUT_TIMEOUT_S
    while True:
        try:
            item = await asyncio.wait_for(iterator.__anext__(), timeout=limit)
        except StopAsyncIteration:
            return
        limit = STREAM_IDLE_TIMEOUT_S if is_output(item) else FIRST_OUTPUT_TIMEOUT_S
        yield item


def is_delta_event(event: Any) -> bool:
    """Whether a Responses or Messages stream event carries model output."""
    return "delta" in str(getattr(event, "type", "") or "")


def without_nul(value: Any) -> Any:
    """DeepSteam: some services refuse a text with a NUL, which PDF files leave in it."""
    if isinstance(value, str):
        return value.replace("\0", "")
    if isinstance(value, list):
        return [without_nul(item) for item in value]
    if isinstance(value, dict):
        return {key: without_nul(item) for key, item in value.items()}
    return value


#: DeepSteam: words of the services for an answer that their safety check stopped.
_DECLINED = frozenset({"content_filter", "refusal", "sensitive"})
#: DeepSteam: the models whose service marked the end of its last answer.
_marks_end: set[tuple[str, str]] = set()


def check_end(route: str, model: str, ended: bool) -> None:
    """DeepSteam: raise when a stream closed before the answer was complete (ADR 0100).

    A relay that loses its provider closes the stream in good order, and half
    an answer looked like a whole one. Some services never mark an end, or not
    always, so only one that did it the last time is held to it.
    """
    if ended:
        _marks_end.add((route, model))
    elif (route, model) in _marks_end:
        _marks_end.remove((route, model))
        raise ConnectionError("Connection error: the stream ended before the answer was complete")


def _delivery_tracker(
    callback: Callable[[str], Awaitable[None]], delivered: list[bool]
) -> Callable[[str], Awaitable[None]]:
    async def forward(value: str) -> None:
        if value:
            delivered[0] = True
        await callback(value)

    return forward


class LLMProvider(ABC):
    """Abstract base class for LLM providers."""

    _CHAT_RETRY_DELAYS = (1, 2, 4)
    _HTTP_STATUS_PATTERNS = (
        re.compile(r"\bHTTP(?:/\d+(?:\.\d+)?)?\s+(?P<code>[1-5]\d{2})\b", re.IGNORECASE),
        re.compile(
            r"\b(?:error\s+code|http_status|status(?:\s+code)?|status_code)\s*[:=]\s*['\"]?"
            r"(?P<code>[1-5]\d{2})\b|"
            r"['\"](?:code|status|status_code|http_status)['\"]\s*:\s*['\"]?"
            r"(?P<json_code>[1-5]\d{2})\b",
            re.IGNORECASE,
        ),
        re.compile(
            r"^\s*(?:Error(?: calling LLM)?[: ]\s*)?(?P<code>[1-5]\d{2})\s+"
            r"(?:Bad Request|Unauthorized|Forbidden|Not Found|Too Many Requests|"
            r"Internal Server Error|Bad Gateway|Service Unavailable|Gateway Timeout)\b",
            re.IGNORECASE,
        ),
    )
    _SENTINEL = object()

    @staticmethod
    def _coerce_int(value: object, default: int) -> int:
        if isinstance(value, bool):
            return default
        if isinstance(value, int):
            return value
        if isinstance(value, (str, bytes, bytearray)):
            try:
                return int(value)
            except ValueError:
                return default
        return default

    @staticmethod
    def _coerce_float(value: object, default: float) -> float:
        if isinstance(value, bool):
            return default
        if isinstance(value, (int, float)):
            return float(value)
        if isinstance(value, (str, bytes, bytearray)):
            try:
                return float(value)
            except ValueError:
                return default
        return default

    def __init__(self, api_key: str | None = None, api_base: str | None = None):
        self.api_key = api_key
        self.api_base = api_base
        self.generation: GenerationSettings = GenerationSettings()

    async def aclose(self) -> None:
        """Release an SDK/HTTP client owned by this provider.

        Provider implementations intentionally expose a common lifecycle even
        though the underlying SDKs use either ``close`` or ``aclose``.  Most
        providers own no client and therefore make this a cheap no-op.
        """
        client = getattr(self, "_client", None)
        if client is None:
            return
        close = getattr(client, "aclose", None) or getattr(client, "close", None)
        if not callable(close):
            return
        result = close()
        if inspect.isawaitable(result):
            await result

    @staticmethod
    def _sanitize_empty_content(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Replace empty text content that causes provider 400 errors."""
        result: list[dict[str, Any]] = []
        for msg in without_nul(messages):
            content = msg.get("content")

            if isinstance(content, str) and not content:
                clean = dict(msg)
                clean["content"] = (
                    None
                    if (msg.get("role") == "assistant" and msg.get("tool_calls"))
                    else "(empty)"
                )
                result.append(clean)
                continue

            if isinstance(content, list):
                filtered = [
                    item
                    for item in content
                    if not (
                        isinstance(item, dict)
                        and item.get("type") in ("text", "input_text", "output_text")
                        and not item.get("text")
                    )
                ]
                if len(filtered) != len(content):
                    clean = dict(msg)
                    if filtered:
                        clean["content"] = filtered
                    elif msg.get("role") == "assistant" and msg.get("tool_calls"):
                        clean["content"] = None
                    else:
                        clean["content"] = "(empty)"
                    result.append(clean)
                    continue

            if isinstance(content, dict):
                clean = dict(msg)
                clean["content"] = [content]
                result.append(clean)
                continue

            result.append(msg)
        return result

    @staticmethod
    def _tool_cache_marker_indices(tools: list[dict[str, Any]]) -> list[int]:
        """Return indices of tool definitions that should get cache_control markers."""
        n = len(tools)
        if n == 0:
            return []
        if n <= 5:
            return [n - 1]
        return [i for i in range(n - 1, -1, -5)]

    @staticmethod
    def _sanitize_request_messages(
        messages: list[dict[str, Any]],
        allowed_keys: frozenset[str],
    ) -> list[dict[str, Any]]:
        """Keep only provider-safe message keys and normalize assistant content."""
        sanitized = []
        for msg in messages:
            clean = {k: v for k, v in msg.items() if k in allowed_keys}
            if clean.get("role") == "assistant" and "content" not in clean:
                clean["content"] = None
            sanitized.append(clean)
        return sanitized

    @staticmethod
    def _normalize_retry_delays(retry_delays: Sequence[float] | None) -> tuple[float, ...]:
        if retry_delays is None:
            return tuple(float(delay) for delay in LLMProvider._CHAT_RETRY_DELAYS)
        normalized: list[float] = []
        for delay in retry_delays:
            try:
                value = float(delay)
            except (TypeError, ValueError):
                continue
            if value > 0:
                normalized.append(value)
        return tuple(normalized)

    @abstractmethod
    async def chat(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        model: str | None = None,
        max_tokens: int = 4096,
        temperature: float = 0.7,
        reasoning_effort: str | None = None,
        tool_choice: str | dict[str, Any] | None = None,
        **kwargs: Any,
    ) -> LLMResponse:
        """Send a chat completion request."""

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
        **kwargs: Any,
    ) -> LLMResponse:
        """Fallback streaming implementation that emits the full response once."""
        response = await self.chat(
            messages=messages,
            tools=tools,
            model=model,
            max_tokens=max_tokens,
            temperature=temperature,
            reasoning_effort=reasoning_effort,
            tool_choice=tool_choice,
            **kwargs,
        )
        if on_reasoning_delta and response.reasoning_content:
            await on_reasoning_delta(response.reasoning_content)
        if on_content_delta and response.content:
            await on_content_delta(response.content)
        return response

    @classmethod
    def _handle_error(cls, exc: Exception) -> LLMResponse:
        """A failed request as a response that says what the provider said.

        The status goes with it. Without it a wrong key read like a question
        that should be reworded, and a server error was not tried again.
        """
        body = (
            getattr(exc, "body", None)
            or getattr(exc, "doc", None)
            or getattr(getattr(exc, "response", None), "text", None)
        )
        text = str(body).strip()[:500] if body is not None else ""
        status = cls._status_code_from_exception(exc)
        # An error inside a stream carries the 200 that the stream began with.
        code = f"HTTP {status}: " if status is not None and status >= 400 else ""
        return LLMResponse(
            content=f"Error: {code}{text}" if text else f"Error calling LLM: {code}{exc}",
            finish_reason="error",
            failure=exc,
        )

    @classmethod
    def _status_code_from_exception(cls, exc: Exception) -> int | None:
        """Return an HTTP status carried by the exception or its response."""
        response = getattr(exc, "response", None)
        for value in (getattr(exc, "status_code", None), getattr(response, "status_code", None)):
            if isinstance(value, bool):
                continue
            if isinstance(value, int):
                status_code = value
            elif isinstance(value, str) and value.strip().isdigit():
                status_code = int(value.strip())
            else:
                continue
            if 100 <= status_code <= 599:
                return status_code
        return None

    @classmethod
    def _status_code_from_message(cls, content: str) -> int | None:
        """Parse only explicit HTTP status fields and conventional status lines."""
        matches: list[tuple[int, int]] = []
        for pattern in cls._HTTP_STATUS_PATTERNS:
            match = pattern.search(content)
            if match is None:
                continue
            raw_code = match.groupdict().get("code") or match.groupdict().get("json_code")
            if raw_code is not None:
                matches.append((match.start(), int(raw_code)))
        return min(matches)[1] if matches else None

    @classmethod
    def _failure(
        cls,
        content: str | None,
        *,
        status_code: int | None = None,
        exception: Exception | None = None,
    ) -> dict[str, Any]:
        """DeepSteam: the one name of a failure, as in the chat (ADR 0101).

        A list of its own here repeated a request for up to two minutes although
        the balance was used up, because that answer is a 429 as well.
        """
        from integration.model_failures import failure_details

        if exception is None:
            exception = RuntimeError(content or "")
            if status_code is not None:
                exception.status_code = status_code  # type: ignore[attr-defined]
        return failure_details(exception)

    @classmethod
    def _is_transient_error(
        cls,
        content: str | None,
        *,
        status_code: int | None = None,
        exception: Exception | None = None,
    ) -> bool:
        return bool(
            cls._failure(content, status_code=status_code, exception=exception)["retryable"]
        )

    async def _call_with_retry(
        self,
        call: Callable[..., Awaitable[LLMResponse]],
        *,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None,
        model: str | None,
        max_tokens: int,
        temperature: float,
        reasoning_effort: str | None,
        tool_choice: str | dict[str, Any] | None,
        retry_delays: Sequence[float] | None,
        allow_image_fallback: bool = True,
        allow_history_trim: bool = True,
        **kwargs: Any,
    ) -> LLMResponse:
        from deeptutor.services.llm.metrics import measure_provider_call
        from deeptutor.services.llm.room_to_think import with_room_to_think
        from deeptutor.services.llm.multimodal import (
            has_image_parts,
            strip_image_parts,
            strip_image_parts_inplace,
        )

        raw_call = call

        async def measured_call(**call_kwargs: Any) -> LLMResponse:
            call_kwargs["model"] = call_kwargs.get("model") or self.get_default_model()
            return await measure_provider_call(
                raw_call,
                provider=getattr(self, "provider_name", self.__class__.__name__),
                **call_kwargs,
            )

        delays = self._normalize_retry_delays(retry_delays)
        started = time.monotonic()
        attempt = 0
        # Once a delta reached the caller, resending the request would show
        # the learner the same text twice. Track delivery per call.
        delivered = [False]
        callback_keys = ("on_content_delta", "on_reasoning_delta")
        for key in callback_keys:
            callback = kwargs.get(key)
            if callback is not None:
                kwargs[key] = _delivery_tracker(callback, delivered)
        repaired_once = False

        async def send(longest: int) -> LLMResponse:
            return await measured_call(
                messages=messages,
                tools=tools,
                model=model,
                max_tokens=longest,
                temperature=temperature,
                reasoning_effort=reasoning_effort,
                tool_choice=tool_choice,
                **kwargs,
            )

        while True:
            attempt += 1
            status_code = None
            caught_exception = None
            try:
                response = await with_room_to_think(
                    send,
                    route=str(self.api_base or ""),
                    model=model or self.get_default_model(),
                    max_tokens=max_tokens,
                    shown=kwargs.get("on_content_delta") is not None,
                )
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                status_code = self._status_code_from_exception(exc)
                caught_exception = exc
                response = LLMResponse(
                    content=f"Error calling LLM: {exc}",
                    finish_reason="error",
                )

            if response.finish_reason in _DECLINED:
                # DeepSteam: what is there is no whole answer (ADR 0101).
                response = LLMResponse(
                    content="Error: the model's safety check declined it",
                    finish_reason="error",
                    usage=response.usage,
                )
            if response.finish_reason != "error":
                return response
            if caught_exception is None and response.failure is not None:
                caught_exception = response.failure
                status_code = self._status_code_from_exception(caught_exception)

            if not repaired_once and not delivered[0]:
                from deeptutor.services.llm import turn_recovery as recovery

                error_text = (
                    recovery.failure_text(caught_exception)
                    if caught_exception is not None
                    else str(response.content or "")
                )
                if recovery.classify_failure(
                    caught_exception, text=error_text, status=status_code
                ) == recovery.REJECTED and (
                    allow_history_trim or not recovery.is_oversized_request(error_text)
                ):
                    extras = {k: v for k, v in kwargs.items() if k not in callback_keys}
                    fixed, changes = recovery.repair_request(
                        {**extras, "messages": messages, "reasoning_effort": reasoning_effort},
                        error_text,
                    )
                    if changes:
                        repaired_once = True
                        messages = fixed.pop("messages")
                        reasoning_effort = fixed.pop("reasoning_effort", None)
                        kwargs = {
                            **{k: kwargs[k] for k in callback_keys if k in kwargs},
                            **fixed,
                        }
                        logger.warning(
                            "LLM request rejected; retrying once with repairs {}: {}",
                            changes,
                            error_text[:300],
                        )
                        attempt -= 1
                        continue

            if delivered[0]:
                return response

            if not self._is_transient_error(
                response.content,
                status_code=status_code,
                exception=caught_exception,
            ):
                # Stage-2 vision fallback: only degrade to text-only when the
                # caller opted in (model is *not* in the known-vision
                # allowlist). For allowlisted models we trust the images and
                # let the real error surface rather than masking it.
                if allow_image_fallback and has_image_parts(messages):
                    logger.warning(
                        "Non-transient LLM error with image content; model is not"
                        " known vision-capable, retrying once without images"
                    )
                    retry_response = await measured_call(
                        messages=strip_image_parts(messages),
                        tools=tools,
                        model=model,
                        max_tokens=max_tokens,
                        temperature=temperature,
                        reasoning_effort=reasoning_effort,
                        tool_choice=tool_choice,
                        **kwargs,
                    )
                    if retry_response.finish_reason != "error":
                        strip_image_parts_inplace(messages)
                    return retry_response
                return response

            waited = time.monotonic() - started
            if attempt > len(delays) or waited > RETRY_WINDOW_S:
                return response

            failure = self._failure(
                response.content, status_code=status_code, exception=caught_exception
            )
            asked = failure.get("retry_after_ms", 0)
            delay = max(delays[attempt - 1], asked / 1000)
            if asked / 1000 > RETRY_WINDOW_S - waited:
                # The provider asked for a longer wait than is left: asking
                # sooner only earns the next refusal.
                return response
            logger.warning(
                "LLM transient error (attempt {}/{}), retrying in {}s: {}",
                attempt,
                len(delays) + 1,
                delay,
                (response.content or "")[:120].lower(),
            )
            if tell := _waiting.get():
                try:
                    tell({
                        **failure,
                        "wait_seconds": delay,
                        "attempt": attempt,
                        "attempts": len(delays) + 1,
                    })
                except Exception:
                    logger.exception("A page could not be told about the wait for a model")
            await asyncio.sleep(delay)

    async def chat_with_retry(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        model: str | None = None,
        max_tokens: object = _SENTINEL,
        temperature: object = _SENTINEL,
        reasoning_effort: object = _SENTINEL,
        tool_choice: str | dict[str, Any] | None = None,
        retry_delays: Sequence[float] | None = None,
        allow_image_fallback: bool = True,
        allow_history_trim: bool = True,
        **kwargs: Any,
    ) -> LLMResponse:
        """Call chat() with retry on transient provider failures.

        ``allow_image_fallback`` (Stage-2 gate) controls whether a
        non-transient failure carrying images is retried text-only; the
        factory sets it from ``supports_vision`` so known-vision models keep
        their images.
        """
        if max_tokens is self._SENTINEL:
            max_tokens = self.generation.max_tokens
        if temperature is self._SENTINEL:
            temperature = self.generation.temperature
        if reasoning_effort is self._SENTINEL:
            reasoning_effort = self.generation.reasoning_effort

        resolved_max_tokens = self._coerce_int(max_tokens, self.generation.max_tokens)
        resolved_temperature = self._coerce_float(temperature, self.generation.temperature)
        resolved_reasoning_effort = (
            reasoning_effort
            if reasoning_effort is None or isinstance(reasoning_effort, str)
            else None
        )

        return await self._call_with_retry(
            self.chat,
            messages=messages,
            tools=tools,
            model=model,
            max_tokens=resolved_max_tokens,
            temperature=resolved_temperature,
            reasoning_effort=resolved_reasoning_effort,
            tool_choice=tool_choice,
            retry_delays=retry_delays,
            allow_image_fallback=allow_image_fallback,
            allow_history_trim=allow_history_trim,
            **kwargs,
        )

    async def chat_stream_with_retry(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        model: str | None = None,
        max_tokens: object = _SENTINEL,
        temperature: object = _SENTINEL,
        reasoning_effort: object = _SENTINEL,
        tool_choice: str | dict[str, Any] | None = None,
        on_content_delta: Callable[[str], Awaitable[None]] | None = None,
        on_reasoning_delta: Callable[[str], Awaitable[None]] | None = None,
        retry_delays: Sequence[float] | None = None,
        allow_image_fallback: bool = True,
        allow_history_trim: bool = True,
        **kwargs: Any,
    ) -> LLMResponse:
        """Call chat_stream() with the same transient + Stage-2 image retry
        policy as :meth:`chat_with_retry`."""
        if max_tokens is self._SENTINEL:
            max_tokens = self.generation.max_tokens
        if temperature is self._SENTINEL:
            temperature = self.generation.temperature
        if reasoning_effort is self._SENTINEL:
            reasoning_effort = self.generation.reasoning_effort

        resolved_max_tokens = self._coerce_int(max_tokens, self.generation.max_tokens)
        resolved_temperature = self._coerce_float(temperature, self.generation.temperature)
        resolved_reasoning_effort = (
            reasoning_effort
            if reasoning_effort is None or isinstance(reasoning_effort, str)
            else None
        )

        return await self._call_with_retry(
            self.chat_stream,
            messages=messages,
            tools=tools,
            model=model,
            max_tokens=resolved_max_tokens,
            temperature=resolved_temperature,
            reasoning_effort=resolved_reasoning_effort,
            tool_choice=tool_choice,
            retry_delays=retry_delays,
            allow_image_fallback=allow_image_fallback,
            allow_history_trim=allow_history_trim,
            on_content_delta=on_content_delta,
            on_reasoning_delta=on_reasoning_delta,
            **kwargs,
        )

    @abstractmethod
    def get_default_model(self) -> str:
        """Get the default model for this provider."""
