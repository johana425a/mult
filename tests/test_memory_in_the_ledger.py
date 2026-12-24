"""Tidying the memory waits its turn, goes on after a stop of the app, and
loses nothing the learner writes meanwhile (ADR 0104, cases 1, 5, 7, 11, 17)."""
from __future__ import annotations

import asyncio
from contextlib import contextmanager
import json
import re
import time

import pytest

from deeptutor.services.memory import paths
from deeptutor.services.memory import settings as memory_settings
from deeptutor.services.memory.consolidator import runs, tidy_work
from deeptutor.services.memory.consolidator.modes import _runtime, audit, update
from deeptutor.services.memory.document import Document, Entry, parse, serialize
from deeptutor.services.memory.ids import new_entry_id
from deeptutor.services.memory.snapshot.entity import Entity
from deeptutor.services.memory.store import get_memory_store
from integration import background_work as bg
from tests.test_background_work_runner import host, pytestmark  # noqa: F401


class Memory:
    def __init__(self):
        self.asked, self.gates, self.answer, self.count = [], {}, lambda _prompt: '{"edits": [], "facts": []}', 3
        self.settings = memory_settings.MemorySettings()

    def write(self, *texts, key='notebook'):
        entries = [Entry(id=new_entry_id(), section='Topics', text=text, refs=[f'notebook:n{at + 1}']) for at, text in enumerate(texts)]
        path = paths.l2_file(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(serialize(Document(title='notebook memory', sections=[('Topics', entries)])), 'utf-8')
        return [entry.id for entry in entries]

    def texts(self, key='notebook'):
        path = paths.l2_file(key)
        return [entry.text for entry in parse(path.read_text('utf-8')).all_entries()] if path.exists() else []

    async def stream(self, *, prompt, system_prompt, outcome=None, **_more):
        self.asked.append(prompt)
        number = len(self.asked)
        if gate := self.gates.get(number):
            await gate.wait()
        answer = self.answer(prompt)
        if isinstance(answer, Exception):
            raise answer
        yield answer
        if outcome is not None:
            outcome.finish_reason = 'stop'

    async def until_asked(self, number):
        async with asyncio.timeout(20):
            while len(self.asked) < number:
                await asyncio.sleep(0.02)


async def over(run):
    async with asyncio.timeout(20):
        while run.active:
            await asyncio.sleep(0.02)
    return run.status


def stages(run):
    return [event.payload['stage'] for event in run.events]


@pytest.fixture
def memory(host, tmp_path, monkeypatch):  # noqa: F811
    memory = Memory()

    async def complete(**_request):
        raise ConnectionError('connection reset by peer')

    records = lambda _surface: [Entity(id=f'n{at}', label=f'n{at}', ts=f'2026-12-2{at}T08:00:00+00:00', content='渗透压。' * 260)  # noqa: E731
                                for at in range(1, memory.count + 1)]
    monkeypatch.setattr(paths, 'memory_root', lambda: tmp_path / 'memory')
    for module in (audit, update):
        monkeypatch.setattr(module, 'load_memory_settings', lambda: memory.settings)
    monkeypatch.setattr(memory_settings, 'load_memory_settings', lambda: memory.settings)
    monkeypatch.setattr(update.snap, 'read_snapshot', records)
    monkeypatch.setattr(_runtime, 'llm_stream', memory.stream)
    monkeypatch.setattr(_runtime, 'llm_complete', complete)
    monkeypatch.setattr('deeptutor.services.llm.get_llm_config', lambda: type('Config', (), {'model': 'mock'}))
    monkeypatch.setattr(runs, '_manager', None)

    @contextmanager
    def here(_work):
        yield
    bg.define_work(tidy_work.KIND, bg.Kind(tidy_work._steps, tidy_work._do, tidy_work._product, scope=here))
    return memory


def run(story):
    return asyncio.run(asyncio.wait_for(story(), 60))


def fact(prompt):
    """A fact of the first record that is offered in this part."""
    ref = re.search(r'- (notebook:n\d)', prompt)[1]
    return json.dumps({'facts': [{'text': 'about ' + ref, 'section': '', 'refs': [ref]}], 'edits': []})


def start(mode='update', key='notebook', **more):
    return runs.get_run_manager().start(layer='L2', key=key, mode=mode, **more)


def test_an_update_is_followed_by_its_other_passes(memory):
    memory.answer = lambda prompt: fact(prompt) if 'notebook:n' in prompt and 'Chunk-local' in prompt else '{"edits": []}'

    async def story():
        one = await start(budget=3)
        assert await over(one) == 'done'
        return one
    one = run(story)
    assert set(memory.texts()) >= {'about notebook:n1', 'about notebook:n2'}
    assert stages(one)[0] == 'run_started' and stages(one)[-1] == 'run_ended'
    # One look for repeats finds none, so there is no second one. Then the sources are joined.
    modes = [event.payload['mode'] for event in one.events if event.payload['stage'] == 'progress']
    assert modes == ['update'] * (len(modes) - 1) + ['dedup']
    assert any('rewrote' in event.payload for event in one.events)


def test_a_second_run_waits_and_the_same_one_is_joined(memory):
    memory.write('one', 'two')

    async def story():
        memory.gates[1] = asyncio.Event()
        first = await start('dedup')
        await memory.until_asked(1)
        assert (await start('dedup')).id == first.id
        second, elsewhere = await start('audit'), await start('merge', key='quiz')
        assert await over(elsewhere) == 'done'  # Another document has nothing to wait for.
        assert (first.status, second.status, len(memory.asked)) == ('running', 'queued', 1)
        memory.gates[1].set()
        assert [await over(first), await over(second)] == ['done', 'done']
    run(story)


def test_every_line_number_means_the_line_the_model_was_shown(memory):
    """Parts of one check are cut from one view. The first removes a line, the second corrects one below it."""
    memory.settings = memory_settings.MemorySettings(chunking=memory_settings.ChunkingSettings(min_chunk_chars=100))
    ids = memory.write('wrong', 'keep', 'to correct')
    seen = []

    def answer(prompt):
        seen.append(prompt)
        if len(seen) == 1:
            return '{"edits": [{"op": "delete", "line_start": 4, "line_end": 4}]}'
        if len(seen) == 2:
            return '{"edits": [{"op": "replace", "line": 6, "new_text": "corrected", "refs": ["notebook:n3"]}]}'
        return '{"edits": []}'
    memory.answer = answer

    async def story():
        return await over(await start('audit', budget=2))
    assert run(story) == 'done' and len(seen) >= 2 and ids
    assert memory.texts() == ['keep', 'corrected']


def test_what_the_learner_writes_meanwhile_stays(memory):
    memory.write('one', 'two', 'three')
    memory.answer = lambda _prompt: json.dumps({'edits': [
        {'op': 'replace', 'line': 4, 'new_text': 'from the model', 'refs': ['notebook:n1']},
        {'op': 'delete', 'line_start': 5, 'line_end': 5}, {'op': 'delete', 'line_start': 6, 'line_end': 6}]})

    async def story():
        memory.gates[1] = asyncio.Event()
        one = await start('audit')
        await memory.until_asked(1)
        mine = paths.l2_file('notebook').read_text('utf-8').replace('- one', '- mine').replace('- two', '- also mine')
        await get_memory_store().overwrite_doc('L2', 'notebook', mine)
        memory.gates[1].set()
        assert await over(one) == 'done'
    run(story)
    assert memory.texts() == ['mine', 'also mine']


def test_stop_ends_a_run_and_one_that_waits(memory):
    memory.write('one', 'two')

    async def story():
        manager = runs.get_run_manager()
        memory.gates[1] = asyncio.Event()
        first = await start('dedup')
        await memory.until_asked(1)
        second = await start('audit')
        assert await manager.cancel(second.id) and await over(second) == 'cancelled'
        assert first.active
        assert await manager.cancel(first.id) and await over(first) == 'cancelled'
        assert not await manager.cancel(first.id)
        assert await over(await start('dedup')) == 'done'
        assert len(memory.asked) == 2
        return first
    assert stages(run(story))[-2:] == ['cancelled', 'run_ended']


def test_a_stop_during_a_write_does_not_forget_what_was_read(memory, monkeypatch):
    """Otherwise the facts are in the document and their records are read again."""
    memory.answer, memory.count, real = fact, 1, _runtime._atomic_write

    async def story():
        one, there = await start(), asyncio.get_running_loop()

        def write(path, text):
            asyncio.run_coroutine_threadsafe(runs.get_run_manager().cancel(one.id), there).result(10)
            time.sleep(0.5)
            real(path, text)
        monkeypatch.setattr(_runtime, '_atomic_write', write)
        assert await over(one) == 'cancelled'
    run(story)
    assert memory.texts() == ['about notebook:n1']
    assert update.load_l2_meta('notebook').seen_entity_refs == {'notebook:n1'}


def test_a_model_that_cannot_be_reached_is_said_and_asked_again(memory):
    memory.write('one', 'two')
    memory.answer = lambda _prompt: ConnectionError('connection reset by peer') if len(memory.asked) < 2 else '{"edits": []}'

    async def story():
        one = await start('dedup')
        assert await over(one) == 'done'
        return one
    [waiting] = [event.payload for event in run(story).events if event.payload['stage'] == 'waiting']
    assert 'The model connection was interrupted.' in waiting['message']


def test_a_refused_request_ends_the_run_with_its_sentence(memory, monkeypatch):
    memory.write('one', 'two')

    async def complete(**_request):
        raise RuntimeError('Error code: 400 - invalid_request_error')
    memory.answer = lambda _prompt: RuntimeError('Error code: 400 - invalid_request_error')
    monkeypatch.setattr(_runtime, 'llm_complete', complete)

    async def story():
        one = await start('dedup')
        assert await over(one) == 'error'
        return one
    assert 'could not accept this request' in run(story).error


def test_undo_takes_the_last_change_back_but_not_under_a_running_one(memory):
    memory.write('one', 'two')
    memory.answer = lambda _prompt: '{"edits": [{"op": "delete", "line_start": 5, "line_end": 5}]}' if len(memory.asked) == 1 else '{"edits": []}'

    async def story():
        manager = runs.get_run_manager()
        one = await start('dedup')
        assert await over(one) == 'done' and memory.texts() == ['one']
        memory.gates[3] = asyncio.Event()
        other = await start('audit')
        await memory.until_asked(3)
        with pytest.raises(runs.RunBusyError):
            await manager.undo_last(one.id)
        memory.gates[3].set()
        await over(other)
        while one.undo_stack:
            await manager.undo_last(one.id)
        assert memory.texts() == ['one', 'two']
    run(story)


def test_after_a_restart_the_page_finds_its_run_again(memory):
    memory.write('one', 'two')

    async def story():
        memory.gates[1] = asyncio.Event()
        one = await start('dedup')
        await memory.until_asked(1)
        waits = await start('audit')
        # Another process knows only what the ledger knows.
        runs.reset_run_manager_for_tests()
        manager = runs.get_run_manager()
        again = await manager.find(waits.id)
        assert again is not waits and (again.mode, again.key, again.active) == ('audit', 'notebook', True)
        assert {each.id for each in await manager.list_for('L2', 'notebook')} == {one.id, waits.id}
        assert await manager.active_for('L2', 'quiz') is None
        assert await manager.cancel(waits.id) and await over(again) == 'cancelled'
        memory.gates[1].set()
        assert await over(await manager.find(one.id)) == 'done'
        # An open page goes on after the last event that it has seen.
        assert min(event.seq for event in again.events) > len(one.events)
    run(story)


def test_a_run_of_another_memory_is_not_shown(memory, tmp_path, monkeypatch):
    memory.write('one', 'two')

    async def story():
        one = await start('dedup')
        await over(one)
        monkeypatch.setattr(paths, 'memory_root', lambda: tmp_path / 'somebody else')
        manager = runs.get_run_manager()
        assert await manager.find(one.id) is None and await manager.list_for() == []
        assert not await manager.cancel(one.id)
    run(story)


def test_without_a_ledger_it_is_done_one_after_the_other(memory, monkeypatch):
    memory.write('one', 'two')
    monkeypatch.setenv('DEEPSTEAM_HOST_MODELS', '0')

    async def story():
        memory.gates[1] = asyncio.Event()
        first = await start('dedup')
        await memory.until_asked(1)
        second = await start('audit')
        await asyncio.sleep(0.3)
        assert second.active and len(memory.asked) == 1
        memory.gates[1].set()
        assert [await over(first), await over(second)] == ['done', 'done']
        assert len(memory.asked) == 3
    run(story)
