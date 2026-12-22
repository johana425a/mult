"""What a conversation is called until it has a title of its own."""

from __future__ import annotations

PLACEHOLDER_TITLE = "New conversation"


def title_from_message(text: str) -> str:
    """The first words the learner wrote, on one line."""
    line = " ".join(str(text or "").split())
    return line[:50] + ("..." if len(line) > 50 else "")
