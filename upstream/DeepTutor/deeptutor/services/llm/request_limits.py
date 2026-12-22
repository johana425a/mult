"""Requests a model refuses for one setting go again without it (ADR 0057).

Names tell us what most models accept. A relay under the learner's own address
can serve any model under any name, and a new model can refuse what its
predecessor took. The service then names the setting in its answer. It is left
out, the request goes again, and the same route and model are not asked for it
a second time while the program runs.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

from loguru import logger

from .request_compat import error_text

_REFUSED: dict[tuple[str, str], set[str]] = {}
_REFUSAL = ("unsupported", "not support", "only the default", "not allowed", "conflict")


def _status(exc: Exception) -> Any:
    return getattr(exc, "status_code", None) or getattr(
        getattr(exc, "response", None), "status_code", None
    )


def refused_setting(exc: Exception, request: dict[str, Any]) -> str | None:
    """The one setting of *request* that the service named in its refusal."""
    if _status(exc) not in {400, 422}:
        return None
    text = error_text(exc)
    if not any(marker in text for marker in _REFUSAL):
        return None
    if "max_tokens" in request and "max_completion_tokens" in text:
        return "max_tokens"
    # GPT-5.6 and later call tools over Chat Completions only without reasoning.
    if (
        request.get("tools")
        and "messages" in request
        and request.get("reasoning_effort") != "none"
        and "reasoning_effort" in text
        and "tools" in text
    ):
        return "reasoning_with_tools"
    if "temperature" in request and "temperature" in text:
        return "temperature"
    return None


def _without(request: dict[str, Any], refused: set[str]) -> dict[str, Any]:
    request = dict(request)
    if "temperature" in refused:
        request.pop("temperature", None)
    if "max_tokens" in refused and "max_tokens" in request:
        request["max_completion_tokens"] = request.pop("max_tokens")
    if "reasoning_with_tools" in refused and request.get("tools"):
        request["reasoning_effort"] = "none"
    return request


async def create_within_limits(
    create: Callable[..., Awaitable[Any]], request: dict[str, Any], *, route: str
) -> Any:
    """Send *request*, leaving out the settings this route and model refuse."""
    refused = _REFUSED.setdefault((route, str(request.get("model") or "").lower()), set())
    while True:
        sent = _without(request, refused)
        try:
            return await create(**sent)
        except Exception as exc:
            setting = refused_setting(exc, sent)
            # A setting that is already left out cannot be the cause again.
            if setting is None or setting in refused:
                raise
            refused.add(setting)
            logger.warning("model={} refuses {}; sending the request without it", request.get("model"), setting)


__all__ = ["create_within_limits", "refused_setting"]
