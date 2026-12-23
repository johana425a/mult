"""Detect or suggest a model context window during settings diagnostics."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime, timezone
import logging
from typing import Any
from urllib.parse import urlsplit

import aiohttp

from deeptutor.services.keypool import primary_api_key
from deeptutor.services.llm.config import LLMConfig
from deeptutor.services.llm.context_window import (
    coerce_positive_int,
    default_context_window_for_model,
    known_context_window,
)
from deeptutor.services.llm.openai_http_client import disable_ssl_verify_enabled
from deeptutor.services.llm.utils import build_auth_headers, is_local_llm_server

logger = logging.getLogger(__name__)

_CONTEXT_WINDOW_KEYS = (
    "context_window",
    "context_window_tokens",
    "context_length",
    "context_size",
    "max_context_tokens",
    "max_context_length",
    "max_model_len",
    "max_sequence_length",
    "n_ctx",
)


@dataclass(frozen=True)
class ContextWindowDetectionResult:
    """Structured context-window detection output."""

    context_window: int
    source: str
    detail: str
    detected_at: str


def _model_aliases(model: str) -> set[str]:
    value = (model or "").strip().lower()
    if not value:
        return set()
    aliases = {value}
    if "/" in value:
        aliases.add(value.split("/", 1)[1])
    return {item for item in aliases if item}


def _record_identities(item: Mapping[str, Any]) -> set[str]:
    aliases: set[str] = set()
    for key in ("id", "model", "name"):
        aliases.update(_model_aliases(str(item.get(key, "") or "")))
    return aliases


def _recursive_context_window(value: Any) -> int | None:
    if isinstance(value, Mapping):
        for key in _CONTEXT_WINDOW_KEYS:
            parsed = coerce_positive_int(value.get(key))
            if parsed is not None:
                return parsed
        # Search metadata containers only, never unrelated models/endpoints.
        for key in ("meta", "metadata", "limits", "capabilities", "model_info"):
            parsed = _recursive_context_window(value.get(key))
            if parsed is not None:
                return parsed
    elif isinstance(value, list):
        for nested in value:
            parsed = _recursive_context_window(nested)
            if parsed is not None:
                return parsed
    return None


def _iter_model_records(payload: Any) -> Iterable[Mapping[str, Any]]:
    if isinstance(payload, list):
        for item in payload:
            if isinstance(item, Mapping):
                yield item
        return
    if not isinstance(payload, Mapping):
        return
    if _record_identities(payload):
        yield payload
    for key in ("data", "models", "result", "items"):
        items = payload.get(key)
        if isinstance(items, list):
            for item in items:
                if isinstance(item, Mapping):
                    yield item


def _extract_context_window_from_payload(payload: Any, model: str) -> int | None:
    target_aliases = _model_aliases(model)
    if not target_aliases:
        return None

    records = list(_iter_model_records(payload))
    # Exact full IDs win over namespace-stripped aliases. Ambiguous aliases
    # must not select whichever provider/quantization happened to sort first.
    exact = [
        item
        for item in records
        if any(
            str(item.get(key, "")).strip().lower() == model.strip().lower()
            for key in ("id", "model", "name")
        )
    ]
    candidates = exact or [item for item in records if _record_identities(item) & target_aliases]
    windows = {_recursive_context_window(item) for item in candidates}
    windows.discard(None)
    return windows.pop() if len(windows) == 1 else None


async def _read_json(
    url: str,
    llm_config: LLMConfig,
    *,
    on_log: Callable[[str], None] | None = None,
) -> Any:
    headers = build_auth_headers(primary_api_key(llm_config.api_key), llm_config.binding)
    headers.pop("Content-Type", None)

    timeout = aiohttp.ClientTimeout(total=12)
    connector = aiohttp.TCPConnector(ssl=False) if disable_ssl_verify_enabled() else None
    try:
        async with aiohttp.ClientSession(
            timeout=timeout,
            connector=connector,
            trust_env=True,
        ) as session:
            async with session.get(url, headers=headers) as response:
                if response.status != 200:
                    if on_log is not None:
                        on_log(
                            f"`GET {url}` returned HTTP {response.status}; skipping metadata detection."
                        )
                    return None
                return await response.json()
    except Exception as exc:
        logger.debug("Context-window metadata request failed for %s: %s", url, exc)
        if on_log is not None:
            on_log(f"Could not read `{url}` for context-window metadata: {exc}")
        return None


async def _detect_from_models_endpoint(
    llm_config: LLMConfig,
    *,
    on_log: Callable[[str], None] | None = None,
) -> int | None:
    base_url = str(llm_config.base_url or llm_config.effective_url or "").strip()
    if not base_url:
        return None
    payload = await _read_json(f"{base_url.rstrip('/')}/models", llm_config, on_log=on_log)
    return _extract_context_window_from_payload(payload, llm_config.model)


async def loaded_ollama_window(llm_config: LLMConfig) -> int | None:
    """The tokens that Ollama gave the model it has just loaded; None for every other service.

    The learner sets this size in Ollama. It has nothing to do with what the
    model could hold, and Ollama leaves out what does not fit without a word.
    """
    # A connection is often set up as "OpenAI compatible", so every program on this computer is asked.
    base_url = str(llm_config.base_url or llm_config.effective_url or "").strip()
    address = urlsplit(base_url)
    try:
        own_port = address.port == 11434
    except ValueError:
        return None
    named = "ollama" in (llm_config.binding, llm_config.provider_name)
    if not address.netloc or not (own_port or named or is_local_llm_server(base_url)):
        return None
    running = await _read_json(f"{address.scheme}://{address.netloc}/api/ps", llm_config)
    models = running.get("models") if isinstance(running, Mapping) else None
    # Ollama lists ``qwen3`` as ``qwen3:latest``.
    name = llm_config.model
    if ":" not in name.rpartition("/")[2]:
        name += ":latest"
    for item in models if isinstance(models, list) else []:
        if isinstance(item, Mapping) and name in (item.get("name"), item.get("model")):
            return coerce_positive_int(item.get("context_length"))
    return None


async def detect_context_window(
    llm_config: LLMConfig,
    *,
    on_log: Callable[[str], None] | None = None,
) -> ContextWindowDetectionResult:
    """Detect the current model's context window or fall back to the runtime default."""
    detected_at = datetime.now(timezone.utc).isoformat()
    metadata_window = await _detect_from_models_endpoint(llm_config, on_log=on_log)
    if metadata_window is not None:
        return ContextWindowDetectionResult(
            context_window=metadata_window,
            source="metadata",
            detail="Detected from provider `/models` metadata.",
            detected_at=detected_at,
        )

    known_window = known_context_window(llm_config.model)
    if known_window is not None:
        return ContextWindowDetectionResult(
            context_window=known_window,
            source="known_model",
            detail="Matched exact model context capacity from models.dev (snapshot 2026-09-17).",
            detected_at=detected_at,
        )

    fallback = default_context_window_for_model(
        model=llm_config.model,
        max_tokens=llm_config.max_tokens,
    )
    return ContextWindowDetectionResult(
        context_window=fallback,
        source="default",
        detail="Context capacity is unknown. This is a conservative runtime budget, not a detected model limit.",
        detected_at=detected_at,
    )


__all__ = ["ContextWindowDetectionResult", "detect_context_window", "loaded_ollama_window"]
