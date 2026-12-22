"""Built-in browser speech extension for Immersive Reading."""

from __future__ import annotations

from deeptutor.reading.extensions import (
    ReadingAction,
    ReadingContext,
    ReadingExtensionManifest,
    ReadingExtensionResult,
)
from deeptutor.reading.page_words import spoken_language, spoken_text


class ReadAloudExtension:
    """Return server-verified unit text for the browser's speech API."""

    manifest = ReadingExtensionManifest(
        id="read_aloud",
        version="1.0.0",
        name="Read aloud",
        actions=[ReadingAction(id="read", label="Read aloud")],
        result_types=["browser_speech"],
    )

    def run_action(self, action: str, context: ReadingContext) -> ReadingExtensionResult:
        if action != "read":
            raise ValueError(f"Unsupported read-aloud action: {action}")
        text = spoken_text(context.visible_text)
        return ReadingExtensionResult(
            type="browser_speech",
            payload={"text": text, "locale": spoken_language(text, context.locale)},
        )


__all__ = ["ReadAloudExtension"]
