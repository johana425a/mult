"""What went wrong with an embedding request, for repeating it and for people."""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from dataclasses import dataclass
import re

import httpx

from deeptutor.services.llm.turn_recovery import is_access_blocked

from .adapters.base import EmbeddingProviderError
from .limits import out_of_quota

# What an adapter already repeats by itself; see ``BaseEmbeddingAdapter.REPEATS``.
SERVER = "server"
RATE_LIMIT = "rate_limit"
TRANSPORT = "transport"


@dataclass(frozen=True)
class EmbeddingFailure:
    """``message`` is a whole English sentence, which the interface translates."""

    code: str
    message: str
    retryable: bool


_KEY = EmbeddingFailure(
    "embedding_key_rejected",
    "The embedding service refused the API key. Check the embedding model in Settings, then try again.",
    False,
)
_BLOCKED = EmbeddingFailure(
    "embedding_access_blocked",
    "The embedding service takes no requests from this network location, or the protection of its website stopped them; the API key is not the reason. Check where your proxy or VPN leads, then try again.",
    True,
)
_QUOTA = EmbeddingFailure(
    "embedding_quota",
    "The account of the embedding service has no balance or quota left. Top it up or choose another embedding model in Settings, then try again.",
    False,
)
_MODEL = EmbeddingFailure(
    "embedding_model_unavailable",
    "The embedding service does not offer the selected model at this address. Check the embedding model in Settings, then try again.",
    False,
)
_LIMITED = EmbeddingFailure(
    "embedding_rate_limited",
    "The embedding service is limiting requests. Wait a few minutes, then try again.",
    True,
)
_SILENT = EmbeddingFailure(
    "embedding_unreachable",
    "The embedding service is not answering. Check the network connection, wait a moment, then try again.",
    True,
)
_UNUSABLE = EmbeddingFailure(
    "embedding_unusable",
    "The embedding service gave no usable result. Check in Settings that the selected model is an embedding model, then try again.",
    False,
)
_TOO_LONG = EmbeddingFailure(
    "embedding_input_too_long",
    "The selected embedding model cannot take passages of this length. Choose another embedding model in Settings, then try again.",
    False,
)
_NOT_SET = EmbeddingFailure(
    "embedding_not_set",
    "The embedding model of this knowledge base is missing or not set up. Choose one in Settings, then re-index this knowledge base.",
    False,
)
FAILURES = (_NOT_SET, _KEY, _BLOCKED, _QUOTA, _MODEL, _LIMITED, _SILENT, _UNUSABLE, _TOO_LONG)

_STATUS = re.compile(r"(?:status=|HTTP )(\d{3})\b")
_LENGTH = re.compile(
    r"maximum context length|(?:input|text|prompt|tokens?)\b.{0,60}\b(?:too long|too large|exceeds?)"
    r"|less than \d+ tokens|长度超|过长",
    re.IGNORECASE,
)
_UNUSABLE_RESULT = re.compile(
    r"embedding provider returned|embedding response|parse embeddings|empty data list|embedding vectors",
    re.IGNORECASE,
)
# The sentences of ``services/embedding/config.py`` and ``rag/embedding_binding.py``.
_SETUP = re.compile(
    r"embedding (?:model|api key) not set|no effective embedding endpoint|bound embedding model"
    r"|embedding model bound to|unknown embedding binding",
    re.IGNORECASE,
)
_TRANSPORT_ERRORS = (httpx.TransportError, ConnectionError, TimeoutError, asyncio.TimeoutError)


def _chain(exc: BaseException) -> Iterator[BaseException]:
    seen: set[int] = set()
    current: BaseException | None = exc
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        yield current
        current = current.__cause__ or current.__context__


def _status(exc: BaseException) -> int | None:
    if isinstance(exc, EmbeddingProviderError):
        return exc.status
    if isinstance(exc, httpx.HTTPStatusError):
        return exc.response.status_code
    match = _STATUS.search(str(exc)) if isinstance(exc, (RuntimeError, ValueError)) else None
    return int(match[1]) if match else None


def passing_fault(exc: BaseException) -> str | None:
    """Which kind of passing fault this is, or ``None`` when repeating cannot help."""
    status = _status(exc)
    if status == 429:
        return None if out_of_quota(status, str(exc)) else RATE_LIMIT
    if status is not None:
        return SERVER if status in {408, 425} or (status >= 500 and status != 501) else None
    return TRANSPORT if isinstance(exc, _TRANSPORT_ERRORS) else None


def explain_embedding_failure(exc: BaseException) -> EmbeddingFailure | None:
    """The learner's sentence for a failed embedding request, or ``None`` for other faults."""
    for error in _chain(exc):
        status = _status(error)
        text = str(error)
        if status is not None and out_of_quota(status, text):
            return _QUOTA
        if status is not None and is_access_blocked(status, text):
            return _BLOCKED
        if status in {401, 403}:
            return _KEY
        if status == 429:
            return _LIMITED
        if status in {408, 425} or (status or 0) >= 500:
            return _SILENT
        if status is not None and status >= 400:
            return _TOO_LONG if status == 413 or _LENGTH.search(text) else _MODEL
        if isinstance(error, EmbeddingProviderError) and status is None:
            return _SILENT
        if isinstance(error, _TRANSPORT_ERRORS):
            return _SILENT
        if isinstance(error, ValueError) and _SETUP.search(text):
            return _NOT_SET
        if isinstance(error, (ValueError, EmbeddingProviderError)) and _UNUSABLE_RESULT.search(text):
            return _UNUSABLE
    return None
