"""Reader-facing copy for the engine-injected Overview chapter.

This one page is built **deterministically** — no LLM call — so its wording
cannot come from the model the way every other block's does. It stands with the
other fixed words of a book, one file per language: see :mod:`.fixed_words`.
"""

from __future__ import annotations

from typing import Any

from .fixed_words import fixed_words


def overview_copy(language: str | None) -> dict[str, Any]:
    """The words of the Overview page in *language*."""
    return fixed_words(language)["guide"]


__all__ = ["overview_copy"]
