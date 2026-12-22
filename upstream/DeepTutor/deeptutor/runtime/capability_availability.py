"""Which turn capabilities this installation can really carry out (ADR 0034).

A capability is registered whether or not the parts it needs are here, so the
composer offered an animation without its renderer and an audio overview
without a voice, and the learner found out from a failed answer. Whatever lists
capabilities to a person asks here first.
"""

from __future__ import annotations

from collections.abc import Callable


def _animations() -> bool:
    from deeptutor.agents.math_animator.availability import manim_available

    return manim_available()


def speech_configured() -> bool:
    """Whether Settings name a text-to-speech model that can be used."""
    from deeptutor.services.config.provider_runtime import resolve_tts_runtime_config

    try:
        resolve_tts_runtime_config()
    except Exception:  # noqa: BLE001 - any reason means that there is no voice
        return False
    return True


_NEEDS: dict[str, Callable[[], bool]] = {
    "math_animator": _animations,
    "audio_overview": speech_configured,
}


def capability_available(name: str) -> bool:
    needs = _NEEDS.get(name)
    return needs is None or needs()


__all__ = ["capability_available", "speech_configured"]
