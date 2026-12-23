"""
Generation estimates
====================

What a book will cost to build, derived from the Section Architect's own
templates so the number cannot drift away from what actually gets generated.

Confirming a spine kicks off dozens of LLM calls and many minutes of work. The
reader deserves to know roughly what they are approving *before* they approve
it — and, having approved it, to recognise the shape of what comes back.

The API exposes the per-chapter *basis* rather than a single total, so the
editor can keep the estimate live while chapters are being added, removed, or
retyped without a round trip per keystroke.
"""

from __future__ import annotations

from .agents.page_planner import _TEMPLATES_V2, PROSE_BLOCKS, SHORTEST_BLOCK
from .lengths import Length, in_unit
from .models import ContentType, depth_scale

# Rough throughput of one block, end to end (prompt + generation + persist).
# Prose blocks dominate; the small structured ones are far quicker.
_SECONDS_PER_PROSE_BLOCK = 45.0
_SECONDS_PER_SUPPORT_BLOCK = 15.0


def chapter_basis(
    depth: str | None = None, *, language: str | None = None, length: Length | None = None
) -> dict[str, dict[str, float]]:
    """Per-content-type cost of one chapter at *depth*, or of one that is *length* long.

    Returns ``{content_type: {"blocks": n, "words": n, "seconds": n}}``. The words are
    counted the way readers of *language* count them, which is in characters for some.
    """
    scale = depth_scale(depth)
    basis: dict[str, dict[str, float]] = {}

    for content_type, template in _TEMPLATES_V2.items():
        prose = sum(block_type in PROSE_BLOCKS for block_type, _params in template)
        support = len(template) - prose
        words = in_unit(sum(params.get("target_words", 0) for _, params in template), language)
        if length:
            # The planner shares a short chapter between fewer pieces of prose.
            prose = min(prose, max(1, length.goal // SHORTEST_BLOCK))
        basis[content_type.value] = {
            "blocks": float(prose + support),
            "words": length.goal if length else round(words * scale),
            "seconds": round(
                prose * _SECONDS_PER_PROSE_BLOCK + support * _SECONDS_PER_SUPPORT_BLOCK
            ),
        }

    # The overview chapter is rendered deterministically from the spine — no
    # LLM, no wait. Reporting it as free is the honest answer.
    basis[ContentType.OVERVIEW.value] = {"blocks": 3.0, "words": 0.0, "seconds": 0.0}
    return basis


__all__ = ["chapter_basis"]
