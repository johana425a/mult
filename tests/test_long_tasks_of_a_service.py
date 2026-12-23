"""A service that needs minutes for a picture, a video or a document, and is paid for it (ADR 0100).

It goes on whatever happens to one question about it, so a lost connection or a
busy moment ends nothing, and what is finished is fetched.
"""
from __future__ import annotations

import asyncio
from pathlib import Path
import sys
import time

import httpx
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "upstream" / "DeepTutor"), str(ROOT)]

from deeptutor.services import generation_http  # noqa: E402
from deeptutor.services.imagegen.adapters import dashscope as pictures  # noqa: E402
from deeptutor.services.imagegen.adapters.openai_compat import OpenAICompatImagegenAdapter  # noqa: E402
from deeptutor.services.imagegen.config import ImagegenConfig  # noqa: E402
from deeptutor.services.keypool import KeyPool  # noqa: E402
from deeptutor.services.parsing.engines.mineru import cloud  # noqa: E402
from deeptutor.services.parsing.engines.mineru.config import MinerUError  # noqa: E402
from deeptutor.services.videogen.adapters import async_task, dashscope as videos  # noqa: E402
from deeptutor.services.videogen.config import VideogenConfig  # noqa: E402
from integration import awake  # noqa: E402

SERVICE, FILE = "https://service.example/v1", "https://files.example/result"
LOST, BROKEN = httpx.ConnectError("no network"), httpx.ReadError("the connection broke off")
BUSY = 503


class Service:
    """Answers one question after the other: a failure, a status, a JSON document or the bytes of the file."""

    def __init__(self, begun, about, file):
        self.begun, self.about, self.file, self.asked = begun, list(about), list(file), []

    def __call__(self, request):
        self.asked.append(request.method)
        if request.method == "POST":
            return httpx.Response(200, json=self.begun)
        answers = self.file if request.url.host == "files.example" else self.about
        answer = answers.pop(0) if len(answers) > 1 else answers[0]
        if isinstance(answer, Exception):
            raise answer
        if isinstance(answer, int):
            return httpx.Response(answer, text="the reason")
        return httpx.Response(200, **({"content": answer} if isinstance(answer, bytes) else {"json": answer}))


def ark(status, **more):
    return {"id": "t", "status": status, **more}


def ali(status, **more):
    return {"output": {"task_id": "t", "task_status": status, **more}}


KINDS = {
    "video": (async_task, async_task.AsyncTaskVideogenAdapter, VideogenConfig,
              ark("running"), ark("succeeded", content={"video_url": FILE}), "video/mp4"),
    "video of DashScope": (videos, videos.DashScopeVideogenAdapter, VideogenConfig,
                           ali("RUNNING"), ali("SUCCEEDED", video_url=FILE), "video/mp4"),
    "picture of DashScope": (pictures, pictures.DashScopeImagegenAdapter, ImagegenConfig,
                             ali("RUNNING"), ali("SUCCEEDED", results=[{"url": FILE}]), "image/png"),
}


@pytest.fixture(params=KINDS)
def make(request, monkeypatch):
    """Have it made by a service with these answers."""
    module, adapter, config, running, ready, kind = KINDS[request.param]
    monkeypatch.setattr(generation_http, "_PAUSE_SECONDS", 0)

    def begin(about, file, **settings):
        service = Service(running, [ready if row == "ready" else running if row == "running" else row for row in about], file)
        monkeypatch.setattr(module, "model_http_client",
                            lambda **_: httpx.AsyncClient(transport=httpx.MockTransport(service)))
        asked = config(model="m", base_url=SERVICE, api_key="k", poll_interval=0, **settings)
        service.made = lambda: asyncio.run(adapter().generate("a cell", asked))
        service.kind = kind
        return service

    return begin


def content(made):
    return made[0] if isinstance(made, list) else made


def test_a_lost_question_loses_nothing(make):
    service = make(["running", LOST, BUSY, 429, "ready"], [BROKEN, BUSY, b"the file"])
    assert content(service.made()) == (b"the file", service.kind)
    assert service.asked.count("POST") == 1  # Paid for once.


def test_a_refusal_is_told_at_once(make):
    service = make(["running", 401, "ready"], [b"the file"])
    with pytest.raises(generation_http.GenerationProviderError, match="HTTP 401: the reason"):
        service.made()


def test_the_wait_has_an_end(make):
    for answer, words in ((LOST, "no network"), (BUSY, "HTTP 503"), ("running", "timed out")):
        with pytest.raises(generation_http.GenerationProviderError, match=words):
            make([answer], [b"the file"], poll_timeout=0).made()


def test_a_file_that_cannot_be_fetched_is_named(make):
    with pytest.raises(generation_http.GenerationProviderError, match="broke off"):
        make(["ready"], [BROKEN]).made()


def test_a_closed_lid_takes_nothing_from_the_wait(make, monkeypatch):
    ahead, monotonic = 0.0, time.monotonic
    monkeypatch.setattr(time, "monotonic", lambda: monotonic() + ahead)
    clock = awake.AwakeClock(lambda: monotonic() + ahead)
    monkeypatch.setattr(awake, "seconds", clock.seconds)
    clock.seconds()

    class Sleeping(Service):
        def __call__(self, request):
            nonlocal ahead
            ahead += 3600.0
            return super().__call__(request)

    service = make(["running", "running", "ready"], [b"the file"])
    service.__class__ = Sleeping
    assert content(service.made())[0] == b"the file"


def test_a_picture_that_comes_as_an_address_is_fetched_again(monkeypatch):
    from deeptutor.services.imagegen.adapters import openai_compat

    monkeypatch.setattr(generation_http, "_PAUSE_SECONDS", 0)
    service = Service({"data": [{"url": FILE}]}, [], [BROKEN, b"the picture"])
    monkeypatch.setattr(openai_compat, "model_http_client",
                        lambda **_: httpx.AsyncClient(transport=httpx.MockTransport(service)))
    config = ImagegenConfig(model="m", base_url=SERVICE, api_key="k")
    assert asyncio.run(OpenAICompatImagegenAdapter().generate("a cell", config)) == [(b"the picture", "image/png")]
    assert service.asked.count("POST") == 1


class TestADocumentThatMinerUReads:
    def result(self, answers):
        service = Service({}, answers, [])
        with httpx.Client(transport=httpx.MockTransport(service), base_url=SERVICE) as client:
            return cloud._poll_for_zip(client, "b", "a.pdf", key_pool=KeyPool(["k"]), poll_interval=0, timeout=60)

    @staticmethod
    def row(state, **more):
        return {"code": 0, "data": {"extract_result": [{"file_name": "a.pdf", "state": state, **more}]}}

    def test_a_lost_question_loses_nothing(self):
        done = self.row("done", full_zip_url=FILE)
        assert self.result([self.row("running"), LOST, BUSY, done]) == FILE

    def test_a_refusal_is_told_at_once(self):
        with pytest.raises(MinerUError, match="rejected the token"):
            self.result([401, self.row("done", full_zip_url=FILE)])

    def test_what_it_has_read_is_fetched_again(self, monkeypatch):
        service = Service({}, [], [BROKEN, BUSY, b"the pages"])
        monkeypatch.setattr(cloud, "_PAUSE_SECONDS", 0)
        with httpx.Client(transport=httpx.MockTransport(service)) as client:
            monkeypatch.setattr(cloud.httpx, "get", client.get)
            assert cloud._download(FILE) == b"the pages"
