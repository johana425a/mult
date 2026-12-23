"""A document that takes a while is read as work of the ledger (ADR 0104, second move)."""
from __future__ import annotations

import asyncio
from contextlib import contextmanager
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


def until(work_id, is_so):
    async def look():
        while not is_so(seen := await bg.seen_work(work_id, 'local-admin')):
            await asyncio.sleep(0.05)
        return seen
    return asyncio.run(asyncio.wait_for(look(), 30))
