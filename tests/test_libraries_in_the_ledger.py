"""Whatever writes a knowledge base waits for its turn, as work of the ledger (ADR 0104, fourth move).

The routes, the ledger and the Host are the real ones. Reading and embedding a
file is scripted.
"""
from __future__ import annotations

import asyncio
from contextlib import contextmanager
import importlib
import io
import json
from pathlib import Path

from fastapi import BackgroundTasks, HTTPException, UploadFile
import pytest

from deeptutor.knowledge import library_work
from deeptutor.knowledge.manager import KnowledgeBaseManager
from deeptutor.knowledge.progress_tracker import ProgressTracker
from deeptutor.services import background_work
from integration import background_work as bg
from tests.test_background_work_runner import host, pytestmark  # noqa: F401


class Shelf:
    def __init__(self, router, base):
        self.router, self.base = router, base
        #: What happened, in its order, and what a file waits for.
        self.log, self.gates, self.fails, self.at_once, self.most = [], {}, set(), 0, 0

    async def index(self, name):
        self.at_once += 1
        self.most = max(self.most, self.at_once)
        self.log.append('begin ' + name)
        try:
            if gate := self.gates.get(name):
                await gate.wait()
            else:
                await asyncio.sleep(0.05)
            if name in self.fails:
                raise RuntimeError('scripted')
            self.log.append('end ' + name)
        except asyncio.CancelledError:
            await asyncio.sleep(0.2)  # A write that is on its way.
            self.log.append('left ' + name)
            raise
        finally:
            self.at_once -= 1

    async def upload(self, *names, later=None):
        files = [UploadFile(io.BytesIO(name.encode()), filename=name, size=len(name.encode())) for name in names]
        return (await self.router.upload_files('生化', later or BackgroundTasks(), files, None, None, None, None))['task_id']

    async def reindex(self, **more):
        return await self.router.reindex_knowledge_base('生化', BackgroundTasks(), indexing_llm='', **more)

    async def seen(self, text):
        async with asyncio.timeout(20):
            while text not in self.log:
                await asyncio.sleep(0.02)

    async def work(self):
        return {library_work.task_of(one): one for one in await bg.work_of('local-admin', library_work._target(self.base, '生化'))}

    async def over(self, *tasks):
        async with asyncio.timeout(20):
            while True:
                work = await self.work()
                if all(work[task]['state'] in ('done', 'failed', 'stopped') for task in tasks):
                    return [work[task]['state'] for task in tasks]
                await asyncio.sleep(0.05)

    def progress(self):
        return ProgressTracker('生化', self.base).get_progress()


@pytest.fixture
def shelf(host, tmp_path, monkeypatch):  # noqa: F811
    import deeptutor.services.config as config

    monkeypatch.setattr(config, 'load_config_with_main', lambda *_a, **_k: {})
    router = importlib.import_module('deeptutor.api.routers.knowledge')
    base = tmp_path / 'bases'
    (base / '生化/raw').mkdir(parents=True)
    entry = {'path': '生化', 'rag_provider': 'llamaindex', 'status': 'ready'}
    (base / 'kb_config.json').write_text(json.dumps({'knowledge_bases': {'生化': entry}}), 'utf-8')
    monkeypatch.setattr(router, 'kb_manager', KnowledgeBaseManager(base_dir=str(base)))
    monkeypatch.setattr(router, '_assert_provider_ready', lambda *_a: None)

    class Signature:
        def hash(self):
            return 'sig'
    monkeypatch.setattr('deeptutor.services.rag.embedding_signature.signature_from_embedding_config', Signature)
    monkeypatch.setattr('deeptutor.services.rag.embedding_binding.default_selection', lambda: None)
    monkeypatch.setattr('deeptutor.services.rag.index_versioning.find_matching_version', lambda *_a: None)
    shelf = Shelf(router, base)

    class Service:
        def __init__(self, *_a, **_k):
            pass

        async def add_documents(self, _kb, paths, **_k):
            await shelf.index(Path(paths[0]).name)
            return True

        async def initialize(self, **_k):
            await shelf.index('all')
            return True
    monkeypatch.setattr('deeptutor.knowledge.add_documents.RAGService', Service)
    monkeypatch.setattr('deeptutor.services.rag.service.RAGService', Service)

    @contextmanager
    def here(_work):
        yield
    bg.define_work('library', bg.Kind(library_work._steps, library_work._do, library_work._product, scope=here))
    return shelf


def run(story):
    return asyncio.run(asyncio.wait_for(story(), 60))


def test_two_uploads_wait_for_each_other(shelf):
    async def story():
        shelf.gates['a.md'] = asyncio.Event()
        one = await shelf.upload('a.md')
        await shelf.seen('begin a.md')
        two = await shelf.upload('b.md', 'c.md')
        await asyncio.sleep(0.5)
        assert shelf.log == ['begin a.md']
        assert (await shelf.work())[two]['reason']['code'] == 'other_work'
        shelf.gates['a.md'].set()
        assert await shelf.over(one, two) == ['done', 'done']
    run(story)
    assert shelf.most == 1 and [line for line in shelf.log if line.startswith('end')] == ['end a.md', 'end b.md', 'end c.md']
    assert shelf.progress()['stage'] == 'completed'


def test_a_rebuild_waits_for_the_upload_and_is_not_done_twice(shelf):
    async def story():
        shelf.gates['a.md'] = asyncio.Event()
        one = await shelf.upload('a.md')
        await shelf.seen('begin a.md')
        two, again = await shelf.reindex(), await shelf.reindex()
        assert again['task_id'] == two['task_id'] != one
        shelf.gates['a.md'].set()
        assert await shelf.over(one, two['task_id']) == ['done', 'done']
    run(story)
    assert shelf.log == ['begin a.md', 'end a.md', 'begin all', 'end all']


def test_an_upload_can_be_taken_back_before_its_turn(shelf):
    async def story():
        shelf.gates['a.md'] = asyncio.Event()
        one = await shelf.upload('a.md')
        await shelf.seen('begin a.md')
        two = await shelf.upload('b.md')
        await shelf.router.cancel_indexing_run('生化', two)
        assert shelf.progress()['error_code'] == 'indexing_cancelled'
        with pytest.raises(HTTPException):
            await shelf.router.cancel_indexing_run('生化', two)
        shelf.gates['a.md'].set()
        assert await shelf.over(one, two) == ['done', 'stopped']
    run(story)
    assert shelf.log == ['begin a.md', 'end a.md']
    assert KnowledgeBaseManager(base_dir=str(shelf.base)).config['knowledge_bases']['生化']['status'] == 'ready'


def test_deleting_waits_until_nothing_is_written_any_more(shelf):
    async def story():
        shelf.gates['a.md'] = asyncio.Event()
        await shelf.upload('a.md')
        await shelf.seen('begin a.md')
        await shelf.upload('b.md')
        await shelf.router.delete_knowledge_base('生化')
        shelf.log.append('deleted')
        await asyncio.sleep(0.5)
        assert await shelf.work() == {}
    run(story)
    assert shelf.log == ['begin a.md', 'left a.md', 'deleted'] and not (shelf.base / '生化').exists()


def test_the_ledger_hears_of_a_failure(shelf):
    async def story():
        shelf.fails.add('a.md')
        task = await shelf.upload('a.md')
        assert await shelf.over(task) == ['failed']
        # The next one does not suffer from it.
        assert await shelf.over(await shelf.upload('b.md')) == ['done']
    run(story)


def test_a_base_whose_work_the_ledger_refuses_does_not_stay_busy(shelf, monkeypatch):
    async def full(*_a, **_k):
        raise bg.WorkRefused('WORK_NOT_SAVED', 'The disk is full')
    monkeypatch.setattr(library_work, 'order', full)

    async def story():
        with pytest.raises(Exception, match='The disk is full'):
            await shelf.upload('a.md')
    run(story)
    assert shelf.log == [] and shelf.progress()['stage'] == 'error'
    entry = json.loads((shelf.base / 'kb_config.json').read_text('utf-8'))['knowledge_bases']['生化']
    assert entry['status'] == 'error'


def test_without_a_ledger_it_is_done_as_before(shelf, monkeypatch):
    async def away(*_a, **_k):
        raise bg.HostAway('test')
    monkeypatch.setattr(background_work, 'ask', away)

    async def story():
        later = BackgroundTasks()
        await shelf.upload('a.md', later=later)
        assert shelf.log == [] and len(later.tasks) == 1
        await later()
    run(story)
    assert shelf.log == ['begin a.md', 'end a.md'] and not library_work._here


def web(shelf, name='page', **more):
    async def crawl():
        await shelf.index(name)
        return {'ok': name not in shelf.fails, 'error': 'the page is gone'}
    return library_work.synchronise('web', crawl, kb_name='生化', base_dir=shelf.base, source_id='s1', **{'priority': 'background', **more})


def test_a_synchronisation_waits_too_and_two_who_ask_share_it(shelf):
    async def story():
        shelf.gates['a.md'] = asyncio.Event()
        await shelf.upload('a.md')
        await shelf.seen('begin a.md')
        both = asyncio.gather(web(shelf), web(shelf, priority='next'))
        await asyncio.sleep(0.5)
        assert shelf.log == ['begin a.md']
        shelf.gates['a.md'].set()
        assert await both == [{'ok': True, 'error': 'the page is gone'}] * 2
        # The next day it is done again.
        assert (await web(shelf))['ok']
        assert not library_work._here and not library_work._awaited
    run(story)
    assert shelf.log == ['begin a.md', 'end a.md'] + ['begin page', 'end page'] * 2


def test_a_synchronisation_that_failed_says_so_and_can_be_tried_again(shelf, monkeypatch):
    from deeptutor.services.web_source import sync

    async def crawl(*_a, **_k):
        shelf.log.append('crawl')
        return sync.WebSyncResult(ok=len(shelf.log) > 1, error='the page is gone', pages_added=2)
    monkeypatch.setattr(sync, 'sync_now', crawl)

    async def story():
        ask = {'kb_name': '生化', 'source': {'id': 's1', 'url': 'https://example.org'}, 'base_dir': str(shelf.base)}
        first = await sync.sync_source(**ask)
        assert not first.ok and first.error == 'the page is gone'
        assert (await sync.sync_source(**ask)).pages_added == 2
    run(story)


def test_a_synchronisation_nobody_waits_for_any_more_is_stopped(shelf):
    async def story():
        shelf.gates['page'] = asyncio.Event()
        one, two = asyncio.create_task(web(shelf)), asyncio.create_task(web(shelf))
        await shelf.seen('begin page')
        one.cancel()
        await asyncio.sleep(0.5)
        assert shelf.log == ['begin page']  # Somebody still waits.
        two.cancel()
        await shelf.seen('left page')
        assert (await shelf.over(library_work._target(shelf.base, '生化') + ':s1')) == ['stopped']
    run(story)


def test_an_order_of_an_earlier_run_of_the_app_is_done_from_its_names(shelf, monkeypatch):
    """The process that took the order is gone, and with it the function."""
    async def story():
        shelf.gates['a.md'] = asyncio.Event()
        one = await shelf.upload('a.md')
        await shelf.seen('begin a.md')
        two = await shelf.upload('b.md')
        library_work._here.clear()
        shelf.router.TaskIDManager._task_metadata.pop(two)
        assert await library_work.goes_on(shelf.base, '生化', two)
        shelf.gates['a.md'].set()
        assert await shelf.over(one, two) == ['done', 'done']
        assert not await library_work.goes_on(shelf.base, '生化', two)
        assert shelf.router.TaskIDManager.get_instance().get_task_metadata(two)['status'] == 'completed'
    run(story)
    assert shelf.log[-1] == 'end b.md' and shelf.progress()['stage'] == 'completed'


def test_a_build_whose_models_must_be_confirmed_does_not_go_on_by_itself(shelf):
    manager = shelf.router.kb_manager
    manager.config['knowledge_bases']['生化']['rag_provider'] = 'lightrag'
    manager._save_config()
    with pytest.raises(RuntimeError, match='interrupted'):
        asyncio.run(shelf.router._go_on('create', '生化', shelf.base, 'kb_create_1', {}))
    assert shelf.progress()['error_code'] == 'knowledge_task_interrupted' and shelf.log == []


def test_cancelling_ends_the_files_after_the_current_one_too(shelf, monkeypatch):
    from deeptutor.knowledge.indexing_run import IndexingCancelled

    async def cancelled(name):
        shelf.log.append(name)
        raise IndexingCancelled('test')
    monkeypatch.setattr(shelf, 'index', cancelled)

    async def story():
        await shelf.over(await shelf.upload('a.md', 'b.md'))
    run(story)
    assert shelf.log == ['a.md'] and shelf.progress()['error_code'] == 'indexing_cancelled'
