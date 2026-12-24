"""A document that takes a while is read as work of the ledger (ADR 0104, second move)."""
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager, contextmanager
import threading
import time
from unittest import mock

import pytest

from deeptutor.learning import document_work, whole_documents
from integration import background_work as bg
from tests.test_background_work_runner import host, pytestmark  # noqa: F401
from tests.test_local_documents_in_full import Files, note


class Folder(Files):
    """The files of those tests, with nothing read before it is on the list."""

    def runTest(self):
        pass

    def whole(self, path='笔记.md'):
        return self.ground(path, max_chars=200_000, whole=True, wait=30.0)

    def work(self):
        return asyncio.run(bg._call('GET', '', params={'workspace': 'local-admin'}))['work']


@pytest.fixture
def folder(host, monkeypatch):  # noqa: F811
    @contextmanager
    def here(_work):
        yield  # The workspace is made up, so nobody could look it up by its id.
    bg.define_work('document-text', bg.Kind(document_work._steps, document_work._read_on, document_work._product, scope=here))
    monkeypatch.setattr(whole_documents, 'FIRST_SECONDS', -1.0)
    monkeypatch.setattr(document_work, '_STEP_SECONDS', 0.0)
    files = Folder()
    files.setUp()
    yield files
    files.doCleanups()


def test_it_is_one_piece_of_work_however_often_the_file_changes(folder):
    for sections in (120, 130, 140):
        folder.write('笔记.md', note(sections))
        # The work of the change before may be about to end just now.
        assert f'第 {sections} 节' in folder.whole().excerpt
    work, = folder.work()
    assert until(work['id'], lambda seen: seen['state'] == 'done')['title'] == '笔记.md'


def test_a_look_goes_on_when_somebody_needs_the_text(folder):
    from deeptutor.learning import workspace_sources

    folder.pdf('scan.pdf', 40)
    folder.scans['scan.pdf'] = bool
    source = workspace_sources.file_source('scan.pdf', 'scan.pdf')
    asyncio.run(workspace_sources.reading_progress(source, whole=False))
    whole_documents.wait_until_read()
    assert asyncio.run(workspace_sources.reading_progress(source, whole=False)).state == 'waiting'
    whole_documents.forget_all()  # The app was started again.
    assert [unit['locator']['page'] for unit in folder.whole('scan.pdf').metadata['units']] == list(range(1, 41))


def test_a_reader_that_is_not_there_yet_is_asked_again_later(folder):
    """The backend starts before the service that opens the workspaces."""
    folder.write('笔记.md', note(20))
    metadata = {'path': '笔记.md', 'workspace_id': 'w1'}

    async def refused(*_args, **_request):
        return {'ok': False, 'error': {'code': 'workspace_connection_interrupted', 'retryable': True}}
    with mock.patch('deeptutor.learning.workspace_sources._read_document', refused):
        asyncio.run(document_work.now_wanted(whole_documents._place(metadata).stem, metadata))
        work, = folder.work()
        until(work['id'], lambda seen: (seen['reason'] or {}).get('code') == 'later')
    assert '第 20 节' in folder.whole().excerpt
    until(work['id'], lambda seen: seen['state'] == 'done')


@pytest.fixture
def goals(folder, monkeypatch, tmp_path):
    """Two goals with one scanned book that is just being recognized, and the routes that change them."""
    from deeptutor.api.routers import mastery_path
    from deeptutor.learning import workspace_sources
    from deeptutor.learning.models import LearningModule, TopicMetadata
    from deeptutor.learning.service import LearningService
    from deeptutor.learning.storage import LearningStore

    store = LearningStore(root=tmp_path / 'learning')
    monkeypatch.setattr(mastery_path, 'LearningStore', lambda: store)
    monkeypatch.setattr(mastery_path, '_exclusive_path_mutation', unlocked)
    folder.pdf('scan.pdf', 40)
    folder.scans['scan.pdf'] = bool
    source = workspace_sources.file_source('scan.pdf', 'scan.pdf')
    for path in ('bio', 'cell'):
        LearningService(store).replace_modules_for_path(path, [LearningModule(id=f'{path}_m0', name='酶', order=0)])
        store.put_topic(TopicMetadata(path_id=path, goal='学酶'), [source.model_copy(update={'id': f'{path}-scan'})])
    folder.tickets = threading.Semaphore(2)
    folder.source, folder.routes, folder.store = source, mastery_path, store
    asyncio.run(workspace_sources.begin_reading([source]))
    # The recognizer of these tests shuts the network off while it is at a page.
    assert until_true(lambda: any(folder.answers)) and until_true(folder.work)
    return folder


@asynccontextmanager
async def unlocked(_path):
    yield


def pages_read(goals):
    goals.tickets.release(1_000)
    whole_documents.wait_until_read()
    work, = goals.work()
    until(work['id'], lambda seen: seen['state'] == 'done')
    return len({place['page'] for answer in goals.answers for place in answer})


def test_a_deleted_goal_does_not_have_its_scan_recognized_any_further(goals):
    asyncio.run(goals.routes.delete_progress('bio'))
    assert until_true(lambda: whole_documents._readings)  # The other goal needs it as well.
    assert all(reading.wanted for reading in whole_documents._readings.values())
    asyncio.run(goals.routes.delete_progress('cell'))
    read = pages_read(goals)
    assert 0 < read < 40
    # Whoever asks for the text later goes on from there.
    goals.answers.clear()
    assert [unit['locator']['page'] for unit in goals.whole('scan.pdf').metadata['units']] == list(range(1, 41))
    assert 40 - read <= pages_read(goals) < 40


def test_a_book_of_another_goal_is_read_to_its_end(goals):
    asyncio.run(goals.routes.delete_progress('bio'))
    assert pages_read(goals) == 40


def test_after_a_restart_too_the_book_is_only_looked_at(goals, monkeypatch):
    asked = []
    ask = document_work.background_work.ask

    async def noted(kind, key, **options):
        asked.append((key, options['context']))
        return await ask(kind, key, **options)
    monkeypatch.setattr(document_work.background_work, 'ask', noted)
    for path in ('bio', 'cell'):
        asyncio.run(goals.routes.delete_progress(path))
    work, = goals.work()
    assert asked == [(work['key'], {'whole': False})]
    pages_read(goals)
    # What has ended is not begun again for this.
    asyncio.run(document_work.not_wanted(work['key'], {'path': 'scan.pdf', 'workspace_id': 'w1'}))
    assert len(asked) == 1


def until_true(look):
    limit = time.monotonic() + 30
    while not (found := look()) and time.monotonic() < limit:
        time.sleep(0.02)
    return found


def until(work_id, is_so):
    async def look():
        while not is_so(seen := await bg.seen_work(work_id, 'local-admin')):
            await asyncio.sleep(0.05)
        return seen
    return asyncio.run(asyncio.wait_for(look(), 30))
