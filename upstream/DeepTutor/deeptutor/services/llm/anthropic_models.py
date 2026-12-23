"""What Claude models accept, by the family and version in their name (ADR 0082).

Every place that asks what a Claude model takes asks here; the web app offers
the same levels (``web/lib/reasoning-effort.ts``). Read from Anthropic's
documentation on 2026-12-22. Each generation refuses settings that the one
before it needed, and one refused setting ends the whole request. A version
that is newer than this file gets the rules of the newest one in it.
"""

from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Any

from .effort_levels import nearest_effort, thinking_room

_NAME = re.compile(
    r"claude-(?:(opus|sonnet|haiku|fable|mythos)-)?"
    r"(\d{1,2})(?:[-.](\d{1,2}))?(?!\d)(?:-(opus|sonnet|haiku))?"
)
_ALL = ("low", "medium", "high", "xhigh", "max")
_OFF = frozenset({"none", "minimal", "minimum"})


@dataclass(frozen=True)
class ClaudeRules:
    """What one model takes; see :func:`claude_rules`."""

    #: Levels of ``output_config.effort``, lowest first; empty: it takes a token budget.
    efforts: tuple[str, ...] = ()
    #: Whether it thinks without being asked to.
    thinks_by_default: bool = False
    #: The ``thinking`` value that turns thinking off, for one that thinks by
    #: default; None when nothing does.
    off: str | None = None
    #: Whether a ``temperature`` is accepted.
    temperature: bool = True
    #: Whether a tool can be forced on it.
    forced_tools: bool = True
    #: Whether Anthropic can let an earlier model answer what its safety check declines.
    stand_in: bool = False
    context_window: int | None = None
    output_limit: int = 64_000

    def level(self, effort: str | None) -> str | None:
        """The accepted level nearest to *effort*; None for the model's own default."""
        wanted = (effort or "").strip().lower()
        if not self.efforts or not wanted:
            return None
        if wanted in _OFF:
            # One that cannot stop thinking thinks as little as it can.
            return "low" if self.thinks_by_default and self.off is None else None
        level = nearest_effort(self.efforts, wanted)
        return level if level in self.efforts else None

    def thinking(self, effort: str | None) -> dict[str, Any] | None:
        """The ``thinking`` field of a request; None leaves it out."""
        wanted = (effort or "").strip().lower()
        if wanted in _OFF or not (wanted or self.thinks_by_default):
            off = self.thinks_by_default and self.off
            return {"type": off} if off else None
        # Without ``display`` the newer models send their thoughts as empty text.
        return {"type": "adaptive", "display": "summarized"} if self.efforts else None


def _version(model: str | None) -> tuple[str, tuple[int, int]] | None:
    match = _NAME.search((model or "").lower())
    if match is None or not (family := match[1] or match[4]):
        return None
    return family, (int(match[2]), int(match[3] or 0))


def claude_rules(model: str | None) -> ClaudeRules | None:
    """The rules of *model*; None when its name says neither family nor version."""
    found = _version(model)
    if found is None:
        return None
    family, version = found
    if family in {"fable", "mythos"}:
        return ClaudeRules(
            _ALL, True, None, temperature=False, forced_tools=version < (5, 1),
            stand_in=family == "fable" and version >= (5, 1),
            context_window=1_000_000, output_limit=128_000,
        )
    if version >= (5, 0):
        # Opus 5.5 and Sonnet 5.6 were the first that cannot stop thinking.
        always = version >= {"opus": (5, 5), "sonnet": (5, 6), "haiku": (5, 6)}[family]
        off = None if always else "between_tools" if (family, version) == ("sonnet", (5, 5)) else "disabled"
        return ClaudeRules(
            _ALL, True, off, temperature=False,
            forced_tools=version < ((5, 6) if family == "haiku" else (5, 5)),
            stand_in=version >= {"opus": (5, 0), "sonnet": (5, 5)}.get(family, (99, 0)),
            context_window=1_000_000, output_limit=128_000,
        )
    if version >= (4, 6) and family != "haiku":
        newer = version >= (4, 7)
        return ClaudeRules(
            _ALL if newer else ("low", "medium", "high", "max"),
            temperature=not newer, context_window=1_000_000, output_limit=128_000,
        )
    limit = 4_096 if version < (3, 5) else 8_192 if version < (3, 7) else 64_000
    return ClaudeRules(output_limit=32_000 if family == "opus" and (4, 0) <= version < (4, 5) else limit)


def claude_efforts(model: str | None) -> tuple[str, ...]:
    """The thinking levels a learner can choose for *model*, lowest first."""
    rules = claude_rules(model)
    if rules is None:
        return ()
    if rules.efforts:
        can_stop = not rules.thinks_by_default or rules.off is not None
        return ("none", *rules.efforts) if can_stop else rules.efforts
    _, version = _version(model) or ("", (0, 0))
    return ("none", "low", "medium", "high") if version >= (3, 7) else ()


def claude_output(model: str | None, effort: str | None, max_tokens: int) -> dict[str, Any]:
    """The fields of a request that set its size and how much the model thinks.

    Thinking counts as output, so what it may need is added to *max_tokens*,
    which callers mean for the answer. A limit above the model's own is refused.
    """
    rules = claude_rules(model)
    wanted = (effort or "").strip().lower()
    if rules is not None and rules.efforts:
        level = rules.level(effort)
        thinking = rules.thinking(effort)
        thinks = rules.thinks_by_default and rules.off is None or (thinking or {}).get("type") == "adaptive"
        room = thinking_room(level or "high") if thinks else 0
        return {
            "max_tokens": min(max(1, max_tokens) + room, rules.output_limit),
            **({"thinking": thinking} if thinking else {}),
            **({"output_config": {"effort": level}} if level else {}),
        }
    # An older Claude, or another maker's model behind an Anthropic address.
    limit = rules.output_limit if rules else max(1, max_tokens) + 100_000
    size = min(max(1, max_tokens), limit)
    if rules is None and wanted in _OFF:
        # DeepSeek and others think unless told not to, and a title of a few
        # words then ends before it begins.
        return {"max_tokens": size, "thinking": {"type": "disabled"}}
    if not wanted or wanted in _OFF or rules is not None and not claude_efforts(model):
        return {"max_tokens": size}
    level = nearest_effort(("low", "medium", "high"), wanted)
    budget = {"low": 1_024, "high": max(8_192, size)}.get(level, 4_096)
    budget = min(budget, limit - 4_096)
    return {
        "max_tokens": min(limit, max(size, budget + 4_096)),
        "thinking": {"type": "enabled", "budget_tokens": budget},
    }


__all__ = ["ClaudeRules", "claude_efforts", "claude_output", "claude_rules"]
