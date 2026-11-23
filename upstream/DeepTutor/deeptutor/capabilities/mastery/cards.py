"""Single registry for mastery card tools.

Adding a card tool means adding it here; the lifecycle guard and terminal
handling read this set instead of maintaining private copies.
"""

from __future__ import annotations

CARD_TOOL_NAMES: frozenset[str] = frozenset({
    "mastery_quiz",
    "mastery_explain",
    "mastery_practice",
    "mastery_micro_drill",
    "mastery_reteach",
    "mastery_assess",
})

TERMINAL_CARD_TOOL_NAMES: frozenset[str] = CARD_TOOL_NAMES


def is_card_tool(name: str) -> bool:
    return str(name or "").strip() in CARD_TOOL_NAMES


def is_terminal_card_tool(name: str) -> bool:
    return str(name or "").strip() in TERMINAL_CARD_TOOL_NAMES
