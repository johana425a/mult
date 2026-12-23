"""What one model call costs, from the price lists of the providers (ADR 0101).

This is the only price table. A model that it does not name has no known price:
the cost is then unknown, never the price of some other model. Prices are in US
dollars for one million tokens. They hold for the provider's own service; a
relay sets its own, and a signed-in ChatGPT or Copilot account pays none.

Read on 2026-12-23 from
https://developers.openai.com/api/docs/pricing
https://api-docs.deepseek.com/quick_start/pricing
https://platform.claude.com/docs/en/about-claude/pricing
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import re
from typing import Any


@dataclass(frozen=True)
class Price:
    input: float
    output: float
    cache_read: float
    cache_write: float
    #: From this many input tokens on, the whole request costs ``long``.
    long_from: int | None = None
    long: Price | None = None
    #: DeepSeek: twice the price in its busy hours.
    busy_hours: bool = False


def _openai(input: float, output: float, cache_read: float, cache_write: float) -> Price:
    return Price(input, output, cache_read, cache_write, 272_001,
                 Price(input * 2, output * 1.5, cache_read * 2, cache_write * 2))


_FLASH = Price(0.15, 0.6, 0.003, 0.15, busy_hours=True)
_OPUS = Price(4, 20, 0.2, 5)
_OPUS_OLDER = Price(5, 25, 0.5, 6.25)
_SONNET = Price(2, 10, 0.1, 2.5)
_SONNET_4 = Price(3, 15, 0.3, 3.75)

PRICES: dict[str, dict[str, Price]] = {
    "openai": {
        "gpt-6.3-astra": _openai(8, 40, 0.4, 10),
        "gpt-6.2-sol": _openai(2, 10, 0.1, 2.5),
        "gpt-6.1-terra": _openai(1, 5, 0.05, 1.25),
        "gpt-6-luna": _openai(0.1, 0.5, 0.01, 0.125),
    },
    "deepseek": {
        "deepseek-flash": _FLASH,
        # Retired names that DeepSeek still accepts and bills as Flash.
        "deepseek-v4-flash": _FLASH,
        "deepseek-v4-flash-vision-exp": _FLASH,
        "deepseek-v4-pro": Price(0.66, 1.98, 0.022, 0.66, busy_hours=True),
    },
    "anthropic": {
        "claude-fable-5-2": Price(8, 40, 0.2, 10),
        "claude-fable-5-1": Price(10, 50, 0.25, 12.5),
        "claude-fable-5": Price(10, 50, 1, 12.5),
        "claude-opus-5-6": _OPUS,
        "claude-opus-5-5": _OPUS,
        "claude-opus-5": _OPUS_OLDER,
        "claude-opus-4-8": _OPUS_OLDER,
        "claude-opus-4-7": _OPUS_OLDER,
        "claude-opus-4-6": _OPUS_OLDER,
        "claude-opus-4-5": _OPUS_OLDER,
        "claude-sonnet-5-6": _SONNET,
        "claude-sonnet-5-5": _SONNET,
        "claude-sonnet-5": Price(2, 10, 0.2, 2.5),
        "claude-sonnet-4-6": _SONNET_4,
        "claude-sonnet-4-5": _SONNET_4,
        "claude-haiku-5-5": Price(0.1, 0.5, 0.01, 0.125, 100_001, Price(0.5, 2.5, 0.05, 0.625)),
        "claude-haiku-4-5": Price(1, 5, 0.1, 1.25),
    },
}


def price_of(provider: Any, model: Any) -> Price | None:
    """The price of exactly this model at its own provider, also under its dated name."""
    prices = PRICES.get(str(provider or "").strip().lower(), {})
    name = str(model or "").strip().lower()
    return prices.get(name) or prices.get(re.sub(r"-(?:\d{8}|\d{4}-\d{2}-\d{2})$", "", name))


def _busy(at: float) -> bool:
    """DeepSeek's busy hours. Chinese public holidays are cheaper than counted here."""
    moment = datetime.fromtimestamp(at, timezone.utc)
    return moment.weekday() < 5 and (1 <= moment.hour < 4 or 6 <= moment.hour < 10)


def _tokens(call: dict[str, Any], name: str) -> int:
    value = call.get(name)
    return value if type(value) is int and value > 0 else 0


def call_cost(call: dict[str, Any], at: float) -> float | None:
    """US dollars for one recorded call that began ``at``, or ``None`` when no price is known.

    A refused call is not billed. One that broke off in the middle is, and has
    estimated counts.
    """
    price = price_of(call.get("resolved_provider_id") or call.get("provider"),
                     call.get("resolved_model_id") or call.get("model"))
    if price is None:
        return None
    if call.get("status") == "failed" and call.get("estimated"):
        return 0.0
    prompt = _tokens(call, "prompt_tokens")
    read = min(_tokens(call, "cache_read_input_tokens"), prompt)
    written = min(_tokens(call, "cache_creation_input_tokens"), prompt - read)
    if price.long is not None and price.long_from is not None and prompt >= price.long_from:
        price = price.long
    cost = ((prompt - read - written) * price.input + read * price.cache_read
            + written * price.cache_write + _tokens(call, "completion_tokens") * price.output) / 1e6
    return cost * 2 if price.busy_hours and _busy(at) else cost


def listed_cost(model: Any, prompt_tokens: int, completion_tokens: int) -> float:
    """List price for a log line that knows the model's name only; 0 when no price is known."""
    price = next((found for provider in PRICES if (found := price_of(provider, model))), None)
    return (prompt_tokens * price.input + completion_tokens * price.output) / 1e6 if price else 0.0
