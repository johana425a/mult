"""A book is written on behind the screens, chapter by chapter, as work of the ledger (ADR 0104, third move)."""
from __future__ import annotations

import asyncio
from contextlib import contextmanager
from contextvars import Context
from types import SimpleNamespace
from unittest import mock

import httpx
import pytest

from deeptutor.book import book_work, engine as engine_module
from deeptutor.book.models import BlockStatus, BlockType, BookStatus, Chapter, Page, PageStatus, Spine
from deeptutor.services import background_work
from integration import background_work as bg
from tests.test_background_work_runner import asked, host, pytestmark  # noqa: F401
from tests.test_book_generation import ABook
from tests.test_host_transport import provider  # noqa: F401


class Shelf(ABook):
    """The book of those tests with four chapters."""

    def runTest(self):
        pass

    def setUp(self):
        super().setUp()
        book = self.storage.load_book('b1')
        book.status = BookStatus.SPINE_READY
        self.storage.save_book(book)
        self.storage.save_spine(Spine(book_id='b1', chapters=[
            Chapter(id=f'c{n}', title=f'第{n}章', summary='酶', learning_objectives=['解释活化能'], order=n) for n in range(1, 5)]))
        for n in range(1, 5):
            self.storage.save_page(Page(id=f'p{n}', book_id='b1', chapter_id=f'c{n}', title=f'第{n}章', order=n))
        #: The chapters in the order in which their writing began, and what happens then.
        self.began, self.at = [], {}
        write = self.engine.compiler.compile_page

        async def noted(**asked):
            self.began.append(asked['page'].id)
            if act := self.at.pop(asked['page'].id, None):
                await act()
            return await write(**asked)
        self.engine.compiler.compile_page = noted

    def states(self):
        return [self.storage.load_page('b1', f'p{n}').status.value for n in range(1, 5)]

    async def written(self):
        async with asyncio.timeout(30):
            while self.engine.is_worker_live('b1'):
                await asyncio.sleep(0.02)
        return self.states()

    async def listed(self):
        return (await bg._call('GET', '', params={'workspace': 'local-admin'}))['work']


@pytest.fixture
def shelf(host, monkeypatch):  # noqa: F811
    @contextmanager
    def here(_work):
        yield
    bg.define_work('book', bg.Kind(book_work._steps, book_work._write_one, book_work._product, scope=here))
    book = Shelf()
    book.setUp()
    monkeypatch.setattr(engine_module, 'get_book_engine', lambda: book.engine)
    yield book
    book.doCleanups()


def run(work):
    return asyncio.run(asyncio.wait_for(work, 60))


def test_every_chapter_is_written_once_and_in_order(shelf):
    async def story():
        await shelf.engine.resume_book(book_id='b1')
        assert shelf.engine.generation_overview(shelf.storage.load_book('b1'))['working']
        assert await shelf.written() == ['ready'] * 4
        row, = await shelf.listed()
        return await bg.seen_work(row['id'], 'local-admin')
    work = run(story())
    assert (work['state'], work['title'], len(work['steps'])) == ('done', '生化', 4)
    assert shelf.began == ['p1', 'p2', 'p3', 'p4']
    assert shelf.storage.load_book('b1').status == BookStatus.READY


def test_without_the_host_the_same_chapters_are_written(shelf, host):  # noqa: F811
    host.kill()

    async def story():
        await shelf.engine.resume_book(book_id='b1')
        return await shelf.written()
    assert run(story()) == ['ready'] * 4
    assert shelf.began == ['p1', 'p2', 'p3', 'p4']


def test_a_pause_stops_the_chapter_and_the_next_start_goes_on_there(shelf):
    async def story():
        reached = asyncio.Event()

        async def hold():
            reached.set()
            await asyncio.sleep(60)
        shelf.at['p2'] = hold
        await shelf.engine.resume_book(book_id='b1')
        await reached.wait()
        async with asyncio.timeout(5):
            await shelf.engine.pause_book(book_id='b1')
        assert shelf.states() == ['ready', 'pending', 'pending', 'pending']
        await asyncio.sleep(1)
        assert shelf.began == ['p1', 'p2']
        assert [row['state'] for row in await shelf.listed()] == ['stopped']
        await shelf.engine.resume_book(book_id='b1')
        return await shelf.written()
    assert run(story()) == ['ready'] * 4
    assert shelf.began == ['p1', 'p2', 'p2', 'p3', 'p4']


def test_a_chapter_that_the_reader_opens_is_not_written_twice(shelf):
    async def story():
        async def open_the_third():
            opened.append(asyncio.create_task(shelf.engine.compile_page(book_id='b1', page_id='p3')))
            await asyncio.sleep(0)
        opened = []
        shelf.at['p1'] = open_the_third
        await shelf.engine.resume_book(book_id='b1')
        states = await shelf.written()
        assert (await opened[0]).status == PageStatus.READY
        return states
    assert run(story()) == ['ready'] * 4
    assert sorted(shelf.began) == ['p1', 'p2', 'p3', 'p4']


def test_a_chapter_that_was_saved_just_before_the_app_ended_is_not_written_again(shelf):
    """Issue 58: the chapter is on disk, and the ledger has not heard of it."""
    async def story():
        await shelf.engine.write_in_turn('b1', 'p1', '1')
        before = shelf.storage.load_page('b1', 'p1')
        assert before.status == PageStatus.READY
        await shelf.engine.write_in_turn('b1', 'p1', '1')  # What the next start does.
        after = shelf.storage.load_page('b1', 'p1')
        assert [block.id for block in after.blocks] == [block.id for block in before.blocks]
        assert await shelf.written() == ['ready'] * 4
        return len(shelf.engine.list_pages('b1'))
    assert run(story()) == 4
    assert shelf.began == ['p1', 'p2', 'p3', 'p4']


def test_a_chapter_that_is_opened_while_it_is_written_becomes_urgent(shelf):
    from integration.host_transport import work_here
    urgent = []

    async def story():
        async def open_it():
            urgent.append(work_here().priority)
            # A screen asks without saying what for, and so for the reader.
            opened.append(asyncio.create_task(shelf.engine.compile_page(book_id='b1', page_id='p2'), context=Context()))
            await asyncio.sleep(0.05)
            urgent.append(work_here().priority)

        async def the_next():
            urgent.append(work_here().priority)
        opened = []
        shelf.at.update(p2=open_it, p3=the_next)
        await shelf.engine.resume_book(book_id='b1')
        return await shelf.written()
    assert run(story()) == ['ready'] * 4
    assert urgent == ['background', 'now', 'background']
    assert shelf.began == ['p1', 'p2', 'p3', 'p4']


def test_a_provider_that_fails_pauses_the_book_and_says_so(shelf):
    for writer in shelf.writers.values():
        writer.fail = True

    async def story():
        told = []
        with mock.patch.object(engine_module.BookStream, 'book_event', new=mock.AsyncMock(
                side_effect=lambda name, *_args, **_more: told.append(name))), \
                mock.patch('deeptutor.book.blocks.base._classify_failure', return_value='provider_error'), \
                mock.patch('deeptutor.book.compiler.asyncio', SimpleNamespace(**{**vars(asyncio), 'sleep': mock.AsyncMock()})):
            await shelf.engine.resume_book(book_id='b1')
            await shelf.written()
            async with asyncio.timeout(10):
                while 'compilation_paused' not in told:
                    await asyncio.sleep(0.02)
    run(story())
    book = shelf.storage.load_book('b1')
    assert (book.status, book.metadata['pause_kind']) == (BookStatus.PAUSED, 'provider')
    assert shelf.began == ['p1', 'p2'] and shelf.states()[2:] == ['pending', 'pending']


def ask_a_service(shelf, provider, refused, wait='1'):  # noqa: F811
    """Each part of a chapter asks the model once. The requests with the numbers in ``refused`` meet a limit."""
    from deeptutor.services.llm.exceptions import LLMRateLimitError
    shelf.engine.compiler.options.block_retry_backoff_seconds = 0
    provider.reply = lambda request: request.answer(429, b'{"error": {"message": "Rate limit reached"}}', {'Retry-After': wait}) \
        if len(provider.asked) in refused else request.answer(200, b'{"ok": true}')

    def through(write):
        async def _generate(ctx):
            try:
                await asked(provider)
            except httpx.HTTPStatusError as error:
                raise LLMRateLimitError(f'Error: HTTP 429: {error.response.text}', provider='custom') from error
            return await write(ctx)
        return _generate
    for writer in shelf.writers.values():
        writer._generate = through(writer._generate)


async def for_the_model(shelf):
    async with asyncio.timeout(20):
        while [(row['reason'] or {}).get('code') for row in await shelf.listed()] != ['connection']:
            await asyncio.sleep(0.02)


def test_a_limit_that_passes_does_not_stop_the_book(shelf, provider):  # noqa: F811
    """The chapters failed within a second while the scheduler waited, and the learner had to press Continue."""
    ask_a_service(shelf, provider, refused=(3, 4))

    async def story():
        await shelf.engine.resume_book(book_id='b1')
        await for_the_model(shelf)
        page = shelf.storage.load_page('b1', 'p1')
        # What is written stays, and the rest is not shown as failed.
        assert (page.status, page.error) == (PageStatus.PENDING, '')
        assert [block.status.value for block in page.blocks][:4] == ['ready', 'ready', 'pending', 'pending']
        assert not any('failure' in block.metadata for block in page.blocks)
        assert shelf.engine.is_worker_live('b1') and shelf.storage.load_book('b1').status == BookStatus.COMPILING
        return await shelf.written()
    assert run(story()) == ['ready'] * 4
    # Asked again after the wait it met the limit once more, and waited once more.
    assert shelf.began == ['p1', 'p1', 'p1', 'p2', 'p3', 'p4']
    parts = sum(len(shelf.storage.load_page('b1', f'p{n}').blocks) for n in range(1, 5))
    assert sum(len(writer.written) for writer in shelf.writers.values()) == parts
    assert shelf.storage.load_book('b1').status == BookStatus.READY


def test_a_chapter_that_waits_for_the_model_ends_with_a_pause(shelf, provider):  # noqa: F811
    ask_a_service(shelf, provider, refused=(1, 2), wait='2')

    async def story():
        await shelf.engine.resume_book(book_id='b1')
        await for_the_model(shelf)
        async with asyncio.timeout(1.5):
            await shelf.engine.pause_book(book_id='b1')
        await asyncio.sleep(2.5)
        assert [row['state'] for row in await shelf.listed()] == ['stopped']
        assert shelf.states() == ['pending'] * 4 and shelf.began == ['p1']
        await shelf.engine.resume_book(book_id='b1')
        return await shelf.written()
    assert run(story()) == ['ready'] * 4


def test_a_limit_that_stays_pauses_the_book_after_all(shelf, provider, monkeypatch):  # noqa: F811
    ask_a_service(shelf, provider, refused=range(1, 500), wait='0.01')
    monkeypatch.setattr(engine_module, '_MOST_WAITS', 2)

    async def story():
        await shelf.engine.resume_book(book_id='b1')
        await shelf.written()
    run(story())
    book = shelf.storage.load_book('b1')
    assert (book.status, book.metadata['pause_reason']) == (BookStatus.PAUSED, 'The model service is busy. Wait a moment and try again.')
    assert shelf.began == ['p1'] * 3 + ['p2'] * 3 and shelf.states() == ['error', 'error', 'pending', 'pending']


def test_a_chapter_that_cannot_be_written_does_not_hold_up_the_others(shelf):
    async def fails():
        raise RuntimeError('no such chapter')
    shelf.at['p2'] = fails

    async def story():
        await shelf.engine.resume_book(book_id='b1')
        return await shelf.written()
    assert run(story()) == ['ready', 'pending', 'ready', 'ready']
    assert shelf.began == ['p1', 'p2', 'p3', 'p4']


def test_a_deleted_book_does_not_come_back(shelf):
    async def story():
        reached = asyncio.Event()

        async def hold():
            reached.set()
            await asyncio.sleep(60)
        shelf.at['p2'] = hold
        await shelf.engine.resume_book(book_id='b1')
        await reached.wait()
        assert await shelf.engine.delete_book_and_wait('b1')
        await asyncio.sleep(1)
        assert await shelf.listed() == []
    run(story())
    assert shelf.storage.load_book('b1') is None and shelf.began == ['p1', 'p2']


def test_what_an_earlier_run_has_left_is_written_without_being_asked_for(shelf):
    """The list is there, the engine is new, and nobody has opened the book."""
    book = shelf.storage.load_book('b1')
    book.status = BookStatus.COMPILING
    shelf.storage.save_book(book)
    page = shelf.storage.load_page('b1', 'p1')
    page.status = PageStatus.GENERATING  # The app was closed in the middle of it.
    shelf.storage.save_page(page)

    async def story():
        background_work.lives_here()
        await background_work.ask('book', 'b1', wanted_by='book:b1', title='生化', input={'run': 'before'}, targets=['book:b1'])
        async with asyncio.timeout(30):
            while shelf.states() != ['ready'] * 4:
                await asyncio.sleep(0.02)
        await shelf.written()
    run(story())
    assert shelf.began == ['p1', 'p2', 'p3', 'p4']
    kinds = [block.type for block in shelf.storage.load_page('b1', 'p1').blocks]
    assert BlockType.QUIZ in kinds
    assert all(block.status == BlockStatus.READY for block in shelf.storage.load_page('b1', 'p1').blocks)


def opened_one_by_one(shelf):
    """The learner has chosen that a chapter is written when it is opened."""
    book = shelf.storage.load_book('b1')
    book.status, book.metadata = BookStatus.COMPILING, {'lazy_compile': True}
    shelf.storage.save_book(book)


def test_a_book_written_as_it_is_read_goes_on_only_with_what_was_opened(shelf):
    opened_one_by_one(shelf)

    async def story():
        reached = asyncio.Event()

        async def hold():
            reached.set()
            await asyncio.sleep(60)
        shelf.at['p2'] = hold
        opening = asyncio.create_task(shelf.engine.compile_page(book_id='b1', page_id='p2'))
        await reached.wait()
        await shelf.engine.pause_book(book_id='b1')
        await asyncio.gather(opening, return_exceptions=True)
        await shelf.engine.resume_book(book_id='b1')
        return await shelf.written()
    assert run(story()) == ['pending', 'ready', 'pending', 'pending']
    assert shelf.began == ['p2', 'p2']
    assert shelf.storage.load_book('b1').metadata['lazy_compile']


def test_such_a_book_keeps_to_it_after_the_app_was_closed(shelf):
    opened_one_by_one(shelf)
    book = shelf.storage.load_book('b1')
    book.metadata['run_pages'] = ['p1', 'p3']  # It went on with these two when the app was closed.
    shelf.storage.save_book(book)

    async def story():
        background_work.lives_here()
        work = await background_work.ask('book', 'b1', wanted_by='book:b1', title='生化', input={'run': 'before'}, targets=['book:b1'])
        await bg.ended_work(work)
        return await shelf.written()
    assert run(story()) == ['ready', 'pending', 'ready', 'pending']
    assert shelf.began == ['p1', 'p3']


def test_a_second_pause_does_not_forget_the_chapters_still_to_come(shelf):
    opened_one_by_one(shelf)
    book = shelf.storage.load_book('b1')
    book.status = BookStatus.PAUSED
    book.metadata['stopped_pages'] = ['p1', 'p3']
    shelf.storage.save_book(book)

    async def story():
        reached = asyncio.Event()

        async def hold():
            reached.set()
            await asyncio.sleep(60)
        shelf.at['p1'] = hold
        await shelf.engine.resume_book(book_id='b1')
        await reached.wait()
        await shelf.engine.pause_book(book_id='b1')
        assert shelf.storage.load_book('b1').metadata['stopped_pages'] == ['p1', 'p3']
        await shelf.engine.resume_book(book_id='b1')
        assert await shelf.written() == ['ready', 'pending', 'ready', 'pending']
        # "Write all chapters" is still that.
        await shelf.engine.resume_book(book_id='b1')
        return await shelf.written()
    assert run(story()) == ['ready'] * 4
    assert shelf.began == ['p1', 'p1', 'p3', 'p2', 'p4']


def test_a_provider_that_fails_does_not_lose_them_either(shelf):
    opened_one_by_one(shelf)
    book = shelf.storage.load_book('b1')
    book.metadata['run_pages'] = ['p1', 'p3']
    shelf.storage.save_book(book)

    async def story():
        runtime = await shelf.engine._get_or_create_runtime('b1')
        await shelf.engine._pause_compilation(runtime, book_id='b1', error='no money', reason='')
    run(story())
    assert shelf.storage.load_book('b1').metadata['stopped_pages'] == ['p1', 'p3']


def test_a_chapter_cut_off_while_it_was_opened_is_finished_and_no_other(shelf):
    """Its page says that it is being written, so opening it asks for nothing."""
    opened_one_by_one(shelf)
    page = shelf.storage.load_page('b1', 'p2')
    page.status = PageStatus.GENERATING
    shelf.storage.save_page(page)

    async def story():
        assert await shelf.engine.maybe_resume_on_open('b1')
        assert await shelf.written() == ['pending', 'ready', 'pending', 'pending']
        return await shelf.engine.maybe_resume_on_open('b1')
    assert run(story()) is False
    assert shelf.began == ['p2']
