"""A lid that is closed in the middle of something (ADR 0036): no limit counts that time."""
from __future__ import annotations

import asyncio
from pathlib import Path
import sys
import threading
import time
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "upstream" / "DeepTutor"), str(ROOT)]

from integration import awake, document_jobs, model_failures  # noqa: E402
from integration.server_event_loop import server_loop_factory  # noqa: E402

HOUR = 3600.0


class Lid:
    """While it is closed every clock goes on, and nobody looks at one."""

    def __init__(self) -> None:
        self.ahead = 0.0
        self.clock = awake.AwakeClock(lambda: time.monotonic() + self.ahead)
        self.clock.seconds()

    def close(self) -> None:
        self.ahead += HOUR


@pytest.fixture
def lid(monkeypatch):
    lid = Lid()
    monkeypatch.setattr(awake, "seconds", lid.clock.seconds)
    return lid


def test_only_the_time_awake_counts():
    now = 100.0
    clock = awake.AwakeClock(lambda: now)
    began = clock.seconds()
    now += 15  # Work that holds the program up for a moment counts.
    assert clock.seconds() - began == 15
    now += 12 * HOUR
    assert clock.seconds() - began == 15
    now += 3
    assert clock.seconds() - began == 18


def test_somebody_looks_at_the_clock_while_the_program_is_quiet():
    def watchers():
        return [thread for thread in threading.enumerate() if thread.name == "deepsteam-awake"]

    clock, before = awake.AwakeClock(), len(watchers())
    clock.seconds()
    clock.seconds()
    assert len(watchers()) == before + 1
    assert all(thread.daemon for thread in watchers())


def test_no_wait_of_asyncio_is_over_after_the_sleep(lid):
    async def answer():
        threading.Timer(0.05, lid.close).start()
        await asyncio.sleep(0.3)
        return "there"

    assert awake.run(asyncio.wait_for(answer(), 60)) == "there"


def test_the_loop_of_the_servers_has_this_clock(lid):
    loop = server_loop_factory()
    try:
        before = loop.time()
        lid.close()
        assert loop.time() - before < 60
    finally:
        loop.close()


def test_a_connection_that_the_sleep_broke_is_repeated(lid):
    """The second try is refused after two minutes: the learner has waited enough. Nobody waited here."""
    from deeptutor.services.llm.provider_core import base

    class Provider(base.LLMProvider):
        asked = 0

        async def chat(self, **kwargs):
            self.asked += 1
            if self.asked == 1:
                lid.close()
                return base.LLMResponse(content="Error calling LLM: stream stalled", finish_reason="error")
            return base.LLMResponse(content="the answer")

        def get_default_model(self):
            return "some-model"

    provider = Provider()
    answer = awake.run(provider.chat_with_retry(messages=[{"role": "user", "content": "hi"}], retry_delays=(0.01,)))
    assert (answer.content, provider.asked) == ("the answer", 2)


def test_a_call_that_the_sleep_broke_is_repeated(lid):
    asked = 0

    async def call(_content, _reasoning):
        nonlocal asked
        asked += 1
        if asked == 1:
            lid.close()
            raise TimeoutError("stream stalled")
        return SimpleNamespace(finish_reason="stop", content="the answer")

    assert awake.run(model_failures.invoke_with_recovery(call, delays=(0.01,))).content == "the answer"


def test_a_step_of_a_quiz_that_the_sleep_broke_is_repeated(lid, monkeypatch):
    from deeptutor.runtime.agentic import labeled_step

    asked = 0

    async def call(**_kwargs):
        nonlocal asked
        asked += 1
        if asked == 1:
            lid.close()
            raise ConnectionError("connection reset")
        return "the plan"

    monkeypatch.setattr(labeled_step, "_labeled_call", call)
    monkeypatch.setattr(labeled_step.turn_recovery, "wait_to_repeat_call", lambda *_: asyncio.sleep(0, True))
    assert awake.run(labeled_step.run_labeled_step(stream=None)) == "the plan"


def test_an_index_that_is_being_made_goes_on(lid, monkeypatch):
    from deeptutor.services.rag.pipelines.llamaindex import pipeline

    monkeypatch.setattr(pipeline, "_INDEX_STALL_POLL_SECONDS", 0.05)

    def work():
        lid.close()
        time.sleep(0.3)
        return "the index"

    assert awake.run(pipeline._run_with_stall_guard(work)) == "the index"


def test_a_long_scan_is_read_on(lid, tmp_path):
    helper = tmp_path / "reader.py"
    helper.write_text("import sys, time\nsys.stdin.read()\ntime.sleep(1)\nprint('{\"ok\": true}')\n", encoding="utf-8")
    jobs = object.__new__(document_jobs.DocumentJobs)
    jobs.cache = tmp_path
    jobs.storage = SimpleNamespace(prepare=lambda folder: folder.mkdir())
    jobs.cancelled = lambda _job: threading.Timer(0, lid.close).start() if not lid.ahead else None
    assert jobs._run_child("job", sys.executable, helper, {}, 60) == {"ok": True}
