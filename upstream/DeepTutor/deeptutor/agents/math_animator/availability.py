"""Whether this build can render Manim animations.

DeepSteam (ADR-0034): the installed app ships without Manim, and a learner
cannot add it. Everything that offers or plans an animation asks here first.
"""

from __future__ import annotations

import importlib.util


def manim_available() -> bool:
    return importlib.util.find_spec("manim") is not None


__all__ = ["manim_available"]
