"""What the learner reads when a speech provider fails, in every entry point."""

import httpx

from .base import VoiceProviderError, VoiceProviderHTTPError, VoiceProviderTimeout

PREVIEW_FAILED = (
    "Voice preview failed. Check the provider credentials, model, voice, language and format."
)
PLAYBACK_FAILED = "Speech playback failed. Check the speech model settings and provider connection."
RECOGNITION_FAILED = (
    "The recording could not be turned into text. Check the speech recognition model in Settings > Voice."
)


def _causes(error: BaseException):
    while error is not None:
        yield error
        error = error.__cause__


def voice_failure_message(error: VoiceProviderError, fallback: str = PLAYBACK_FAILED) -> str:
    """Give an actionable diagnosis without echoing upstream text or secrets."""
    if error.public_message:
        return error.public_message
    if isinstance(error, VoiceProviderTimeout):
        return str(error)
    if isinstance(error, VoiceProviderHTTPError):
        if error.status_code == 401:
            return "Speech authentication failed. Check the API key and its region."
        if error.status_code == 403:
            return "Speech access was denied. Check model and voice permissions and the API key region."
        if error.status_code == 404:
            return "Speech endpoint or model was not found. Check the provider URL and model ID."
        if error.status_code in {400, 422}:
            return "Speech parameters were rejected. Check the model, voice, language and audio format."
        if error.status_code == 429:
            return "Speech quota or rate limit was reached. Check your balance and quota, or retry later."
        if error.status_code >= 500:
            return "The speech provider is temporarily unavailable. Try again later."
    if str(error).startswith("No endpoint URL configured"):
        return "This provider has no address yet. Enter it on the provider page, then test again."
    for cause in _causes(error):
        if isinstance(cause, (httpx.TransportError, httpx.InvalidURL)):
            return "Could not connect to the speech provider. Check the provider URL and network connection."
    return fallback
