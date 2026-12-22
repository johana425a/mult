"""What the learner reads when read-aloud or dictation cannot work."""

import asyncio
import io
import json
from pathlib import Path

import httpx
import pytest
from fastapi import HTTPException, UploadFile

from deeptutor.api.routers import voice as router
from deeptutor.services.voice.base import VoiceProviderError, VoiceProviderHTTPError
from deeptutor.services.voice.failure import RECOGNITION_FAILED, voice_failure_message

LOCALES = Path(__file__).resolve().parents[1] / "upstream/DeepTutor/web/locales"
ZH = json.loads((LOCALES / "zh/app.json").read_text(encoding="utf-8"))


def _wrapped(cause: Exception) -> VoiceProviderError:
    try:
        raise VoiceProviderError(f"TTS request error: {cause}") from cause
    except VoiceProviderError as error:
        return error


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (_wrapped(httpx.ConnectError("All connection attempts failed")), "Could not connect"),
        (_wrapped(httpx.UnsupportedProtocol("missing http://")), "Could not connect"),
        (VoiceProviderError("No endpoint URL configured for TTS."), "has no address yet"),
        (VoiceProviderHTTPError("x", status_code=401, body="sk-secret"), "authentication failed"),
        (VoiceProviderHTTPError("x", status_code=404), "was not found"),
        (VoiceProviderHTTPError("x", status_code=503), "temporarily unavailable"),
        (VoiceProviderError("TTS provider returned odd bytes 0x00"), "Speech playback failed"),
    ],
)
def test_every_failure_has_a_reason_in_the_learners_language(error, expected):
    message = voice_failure_message(error)
    assert expected in message
    assert "sk-secret" not in message and "0x00" not in message
    assert ZH[message] != message


def test_read_aloud_and_dictation_send_the_same_reasons(monkeypatch):
    async def refused(*_args, **_kwargs):
        raise _wrapped(httpx.ConnectError("All connection attempts failed"))

    async def odd(*_args, **_kwargs):
        raise VoiceProviderError("DashScope STT returned an unexpected task id.")

    monkeypatch.setattr(router, "synthesize_speech", refused)
    with pytest.raises(HTTPException) as speech:
        asyncio.run(router.text_to_speech(router.TTSRequest(text="你好")))
    assert speech.value.detail.startswith("Could not connect to the speech provider.")

    monkeypatch.setattr(router, "transcribe_audio", odd)
    upload = UploadFile(io.BytesIO(b"abc"), filename="recording.webm")
    with pytest.raises(HTTPException) as dictation:
        asyncio.run(router.speech_to_text(upload, None))
    assert dictation.value.detail == RECOGNITION_FAILED
    assert ZH[RECOGNITION_FAILED]


def test_a_missing_recognition_model_is_known_before_recording(monkeypatch):
    from deeptutor.services.config import provider_runtime

    def missing(*_args, **_kwargs):
        raise ValueError("No active STT model is configured. Set it in Settings > Voice.")

    monkeypatch.setattr(provider_runtime, "resolve_stt_runtime_config", missing)
    problem = asyncio.run(router.speech_to_text_ready())["problem"]
    assert ZH[problem].startswith("还没有设置语音识别模型")
    assert ZH["No active TTS model is configured. Set it in Settings > Voice."]

    monkeypatch.setattr(provider_runtime, "resolve_stt_runtime_config", lambda: object())
    assert asyncio.run(router.speech_to_text_ready()) == {"problem": None}
