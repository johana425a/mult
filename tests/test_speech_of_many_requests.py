"""A lecture is heard in many requests, and an audio lesson is spoken in many (ADR 0100).

One of them that is lost, or that comes at a busy moment, is asked again. What
cannot pass by itself ends the work at once, with a reason for the learner.
"""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest import mock

import httpx
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "upstream" / "DeepTutor"), str(ROOT)]

from deeptutor.capabilities.audio_overview.pipeline import AudioOverviewPipeline  # noqa: E402
from deeptutor.reading.catalog_store import ReadingCatalogStore  # noqa: E402
from deeptutor.reading.ingestion import ReadingIngestionService  # noqa: E402
from deeptutor.reading.store import ReadingStore  # noqa: E402
from deeptutor.services import voice  # noqa: E402
from deeptutor.services.config import provider_runtime  # noqa: E402
from deeptutor.services.voice import again  # noqa: E402
from deeptutor.services.voice.adapters import dashscope, minimax, openai_compat, volcengine  # noqa: E402
from deeptutor.services.voice.base import (  # noqa: E402
    VoiceProviderError,
    VoiceProviderHTTPError,
    VoiceProviderTimeout,
)
from deeptutor.services.voice.config import STTConfig, TTSConfig  # noqa: E402

LOST, BROKEN = httpx.ConnectError("no network"), httpx.ReadError("the connection broke off")
#: What Groq answers when the free minutes of sound of an hour are used.
IN_FIVE_MINUTES = (429, "Rate limit reached for model `whisper-large-v3` on seconds of audio per hour (ASPH): "
                        "Limit 7200, Used 7190, Requested 600. Please try again in 4m55.5s.")
NO_BALANCE = (429, '{"error": {"code": "insufficient_quota", "message": "You exceeded your current quota"}}')


@pytest.fixture(autouse=True)
def waits(monkeypatch):
    """How long the app waited, which takes no time here."""
    waited = []

    async def sleep(seconds):
        waited.append(seconds)

    monkeypatch.setattr(again, "asyncio", SimpleNamespace(sleep=sleep))
    return waited


class Service:
    """Hears what the bytes say, after the failures that are planned for a piece."""

    def __init__(self, monkeypatch, trouble=None, *, times=True):
        self.trouble, self.times, self.asked = dict(trouble or {}), times, []
        monkeypatch.setattr(provider_runtime, "resolve_stt_runtime_config",
                            lambda **_: STTConfig(model="whisper-1", base_url="https://speech.example/v1", api_key="k"))
        monkeypatch.setattr(openai_compat, "model_http_client", self._client)

    def _client(self, *, timeout):
        self.limit = timeout
        return httpx.AsyncClient(transport=httpx.MockTransport(self._answer))

    def _answer(self, request):
        sent = request.read().decode("utf-8", "replace")
        piece = next(name for name in ("one", "two", "three") if f"piece {name}" in sent)
        self.asked.append((piece, "verbose_json" in sent))
        plan = self.trouble.get(piece) or []
        trouble = plan.pop(0) if plan else None
        if isinstance(trouble, Exception):
            raise trouble
        if trouble:
            status, words = trouble
            return httpx.Response(status, text=words)
        cues = [{"start": 1.0, "end": 4.0, "text": f"heard {piece}"}]
        return httpx.Response(200, json={"text": f"heard {piece}", **({"segments": cues} if self.times else {})})

    def pieces(self):
        return [piece for piece, _times in self.asked]


@pytest.fixture
def lecture(tmp_path, monkeypatch):
    """Have a recording of three pieces written down."""
    store, catalog = ReadingStore(tmp_path / "reading"), ReadingCatalogStore(tmp_path / "reading")

    async def cut(_path):
        return [(at * 600.0, at * 600.0 + 600.0, f"piece {name}".encode()) for at, name in enumerate(("one", "two", "three"))]

    async def measure(_path):
        return 1800.0, b"cover"

    monkeypatch.setattr("deeptutor.reading.ingestion._probe_media", measure)

    def write_down():
        service = ReadingIngestionService(store, catalog, media_chunker=cut)
        recording = tmp_path / "第三讲.mp4"
        recording.write_bytes(b"\0" * 3000)
        record = asyncio.run(service.queue_media(recording))
        try:
            asyncio.run(service.process_media(record.material_id))
        except VoiceProviderError:
            pass
        record = catalog.get_material(record.material_id)
        words = [store.unit_text(record.material_id, at + 1) for at in range(store.manifest(record.material_id).unit_count)]
        return record, " ".join(words)

    return write_down


def test_a_lost_connection_and_a_busy_service_do_not_end_a_lecture(monkeypatch, lecture, waits):
    service = Service(monkeypatch, {"one": [LOST], "two": [(503, "busy"), BROKEN, (429, "Too many requests")]})
    record, words = lecture()
    assert record.status == "ready"
    assert [f"heard {name}" in words for name in ("one", "two", "three")] == [True] * 3
    assert service.pieces() == ["one"] * 2 + ["two"] * 4 + ["three"]
    assert waits == [1.0, 1.0, 5.0, 15.0]
    # A model on this computer needs minutes for ten minutes of speech.
    assert service.limit >= 600


def test_a_lecture_goes_on_when_the_service_says_so(monkeypatch, lecture, waits):
    service = Service(monkeypatch, {"two": [IN_FIVE_MINUTES]})
    record, _words = lecture()
    assert record.status == "ready" and service.pieces() == ["one", "two", "two", "three"]
    assert waits == [pytest.approx(295.5)]


@pytest.mark.parametrize("refusal, reason", [
    ((401, "Incorrect API key provided: sk-secret"), "authentication failed"),
    (NO_BALANCE, "quota or rate limit was reached"),
])
def test_what_cannot_pass_ends_it_at_once_with_a_reason(monkeypatch, lecture, waits, refusal, reason):
    service = Service(monkeypatch, {"two": [refusal, refusal]})
    record, _words = lecture()
    assert (record.status, record.error_code) == ("failed", "media_transcription_failed")
    assert reason in record.error_detail and "sk-secret" not in record.error_detail
    assert not waits and "three" not in service.pieces()


def test_a_service_that_stays_away_is_given_up(monkeypatch, lecture, waits):
    service = Service(monkeypatch, {"one": [LOST] * 50})
    record, _words = lecture()
    assert record.status == "failed" and "Could not connect" in record.error_detail
    assert len(service.asked) == 6 and sum(waits) == 81


def test_requests_that_run_into_their_time_limit_are_not_repeated_for_long(monkeypatch, waits):
    now = [0.0]
    monkeypatch.setattr(again, "awake", SimpleNamespace(seconds=lambda: now[0]))

    async def silent():
        now[0] += 60
        raise VoiceProviderTimeout

    with pytest.raises(VoiceProviderError):
        asyncio.run(again.patiently(silent))
    assert now[0] == 180


def test_a_busy_moment_does_not_cost_the_times_of_ten_minutes(monkeypatch):
    service = Service(monkeypatch, {"one": [(429, "Too many requests"), (503, "busy")]})
    heard = asyncio.run(voice.patiently(lambda: voice.transcribe_audio_cues(b"piece one", filename="a.mp3")))
    assert [(cue.start_seconds, cue.timed) for cue in heard] == [(1.0, True)]
    assert service.asked == [("one", True)] * 3


def test_words_without_times_are_not_asked_and_paid_for_twice(monkeypatch):
    service = Service(monkeypatch, times=False)
    heard = asyncio.run(voice.transcribe_audio_cues(b"piece one", filename="a.mp3"))
    assert [(cue.text, cue.timed) for cue in heard] == [("heard one", False)]
    assert len(service.asked) == 1


def test_a_format_that_is_refused_is_left_out(monkeypatch):
    service = Service(monkeypatch, {"one": [(400, "response_format 'verbose_json' is not compatible with the model")]})
    heard = asyncio.run(voice.transcribe_audio_cues(b"piece one", filename="a.mp3"))
    assert heard[0].text == "heard one" and service.asked == [("one", True), ("one", False)]


def test_an_audio_lesson_keeps_its_sound(waits):
    said, trouble = [], [LOST, None, (503, "busy"), None, None]

    async def speak(text, *, voice, response_format):
        said.append((text, voice))
        failure = trouble.pop(0)
        if failure is LOST:
            raise VoiceProviderError("TTS request error") from failure
        if failure:
            raise VoiceProviderHTTPError("busy", status_code=failure[0])
        return f"{voice}: {text}".encode(), "audio/mpeg"

    lesson = AudioOverviewPipeline.__new__(AudioOverviewPipeline)
    lesson._speech_func = speak
    script = SimpleNamespace(segments=[SimpleNamespace(speaker=who, text=text)
                                       for who, text in (("host", "你好"), ("expert", "酶"), ("host", "再见"))])
    parts = asyncio.run(lesson._speak(script, SimpleNamespace(host_voice="A", expert_voice="B")))
    assert [part.decode() for part, _kind in parts] == ["A: 你好", "B: 酶", "A: 再见"]
    assert len(said) == 5 and waits == [1.0, 1.0]


def passes(error):
    with mock.patch.object(again, "_PAUSES", (0.0,)):
        tried = []

        async def fail():
            tried.append(1)
            raise error

        with pytest.raises(VoiceProviderError):
            asyncio.run(again.patiently(fail))
        return len(tried) == 2


def test_each_service_names_its_busy_moments_in_its_own_way(monkeypatch):
    def refused_by(module, adapter, body, **settings):
        answer = httpx.MockTransport(lambda _request: httpx.Response(200, **body))
        monkeypatch.setattr(module, "model_http_client", lambda **_: httpx.AsyncClient(transport=answer))
        config = TTSConfig(model="m", base_url="https://speech.example/v1", api_key="k", voice="v", **settings)
        with pytest.raises(VoiceProviderError) as error:
            asyncio.run(adapter().synthesize("你好", config))
        return error.value

    minimax_says = lambda code: refused_by(  # noqa: E731
        minimax, minimax.MiniMaxTTSAdapter, {"json": {"base_resp": {"status_code": code}}})
    assert [passes(minimax_says(code)) for code in (1002, 1039, 1004, 1008, 2013)] == [True, True, False, False, False]

    doubao_says = lambda code: refused_by(  # noqa: E731
        volcengine, volcengine.VolcengineTTSAdapter, {"text": f'data: {{"code": {code}}}\n\n'})
    assert [passes(doubao_says(code)) for code in (55000031, 45000001)] == [True, False]


@pytest.mark.parametrize("last, again_", [
    ({"event": "task-failed", "error_code": "Throttling.RateQuota"}, True),
    ({"event": "task-failed", "error_code": "InvalidParameter"}, False),
    (None, True),  # The connection is gone.
])
def test_a_recognition_that_breaks_off_is_begun_again(last, again_):
    aiohttp = dashscope.aiohttp

    class Socket:
        def __init__(self):
            self.task, self.said = "", 0

        async def send_str(self, text):
            self.task = self.task or json.loads(text)["header"]["task_id"]

        async def send_bytes(self, _sound):
            pass

        async def receive(self):
            self.said += 1
            header = {"event": "task-started", "task_id": self.task} if self.said == 1 else last
            if header is None:
                return SimpleNamespace(type=aiohttp.WSMsgType.CLOSED)
            return SimpleNamespace(type=aiohttp.WSMsgType.TEXT, json=lambda: {"header": header})

    with pytest.raises(VoiceProviderError) as error:
        asyncio.run(dashscope.DashScopeSTTAdapter()._run_recognition(Socket(), b"\0" * 100, STTConfig(model="m")))
    assert passes(error.value) is again_
