"""A book whose model does not answer says why, and stops where only the reader can help (ADR 0043).

The engine, the compiler, the storage and the naming of the failure are real.
Only the model's refusals are played, as its provider words them.
"""
from __future__ import annotations

import asyncio
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / 'tests'), str(ROOT / 'upstream' / 'DeepTutor')]

from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
import test_book_generation as books  # noqa: E402

from deeptutor.api.routers import book as book_router  # noqa: E402
from deeptutor.book import engine as engine_module  # noqa: E402
from deeptutor.book.agents import page_planner  # noqa: E402
from deeptutor.book.blocks import base  # noqa: E402
from deeptutor.book.failures import model_failure  # noqa: E402
from deeptutor.book.models import (  # noqa: E402
    Block, BookProposal, BookStatus, Chapter, Page, PageStatus, Spine)
from deeptutor.multi_user.book_access import ResolvedBook  # noqa: E402
from deeptutor.services.llm.exceptions import (  # noqa: E402
    LLMAPIError, LLMAuthenticationError, LLMConfigError, LLMRateLimitError)

EMPTY_ACCOUNT = 'The selected provider reports a usage limit for this account. Check that account quota.'
REFUSED_KEY = 'The selected model account needs authorization. Reconnect it in model settings.'


def no_balance() -> LLMAPIError:
    return LLMAPIError("Error: HTTP 402: {'message': 'Insufficient Balance'}", status_code=402, provider='deepseek')


def busy() -> LLMRateLimitError:
    return LLMRateLimitError("Error: HTTP 429: {'message': 'Rate limit reached for requests'}", provider='openai')


def because_of(error: Exception, message: str = 'quiz generation failed') -> Exception:
    try:
        raise base.GenerationFailure(message) from error
    except base.GenerationFailure as failure:
        return failure


class WhatAFailureIsCalled(unittest.TestCase):
    def test_the_reader_is_told_what_only_the_reader_can_end(self):
        no_credit = LLMRateLimitError(
            "Error: HTTP 429: {'message': 'You exceeded your current quota, please check your plan and billing"
            " details.', 'code': 'insufficient_quota'}")
        for error, sentence in (
            (no_balance(), EMPTY_ACCOUNT),
            (no_credit, EMPTY_ACCOUNT),
            (LLMAuthenticationError("Error: HTTP 401: {'message': 'Incorrect API key provided'}"), REFUSED_KEY),
            (LLMConfigError('LLM model not set'), 'Connect or choose a model first.'),
        ):
            with self.subTest(str(error)):
                for shown in (error, because_of(error)):
                    failure = model_failure(shown)
                    self.assertEqual(sentence, failure.message)
                    self.assertTrue(failure.lasting)
                    self.assertFalse(failure.retryable)
        self.assertEqual('model_not_found', model_failure(
            LLMAPIError('The model `x` does not exist', status_code=404)).code)

    def test_what_passes_by_itself_is_no_reason_to_stop(self):
        for error in (busy(), LLMAPIError('server exploded', status_code=500), LLMAPIError('Connection error.')):
            with self.subTest(str(error)):
                failure = model_failure(error)
                self.assertTrue(failure.retryable)
                self.assertFalse(failure.lasting)

    def test_other_faults_are_not_blamed_on_the_model(self):
        for error in (
            because_of(TimeoutError('the drawing timed out'), 'animation generation failed'),
            base.GenerationFailure('LLM returned no visible text content.'),
            ValueError('No spine for book b1'),
        ):
            self.assertIsNone(model_failure(error))


class Refused(books.Writer):
    """A block whose request the provider turns down."""

    error: Exception | None = None

    async def _generate(self, ctx):
        if self.error:
            self.written.append(ctx)
            raise self.error
        return await super()._generate(ctx)


class AThreeChapterBook(books.ABook):
    def setUp(self):
        super().setUp()
        registry = base.BlockGeneratorRegistry()
        self.writers = {kind: Refused(kind) for kind in self.writers}
        for writer in self.writers.values():
            registry.register(writer)
        self.engine.compiler.registry = registry
        self.engine.compiler.options.block_retry_backoff_seconds = 0
        chapters = [Chapter(id=f'c{n}', title=f'第{n}章', order=n) for n in (1, 2, 3)]
        self.storage.save_spine(Spine(book_id='b1', chapters=chapters))
        for chapter in chapters:
            self.storage.save_page(Page(
                id=f'p{chapter.order}', book_id='b1', chapter_id=chapter.id, title=chapter.title, order=chapter.order))
        # The worker clears the model that a request had chosen. There is none here.
        self.enterContext(mock.patch('deeptutor.services.llm.config.set_scoped_llm_config'))

    def answer_with(self, error: Exception | None) -> None:
        for writer in self.writers.values():
            writer.error = error

    @property
    def asked(self) -> int:
        return sum(len(writer.written) for writer in self.writers.values())

    def statuses(self) -> list[PageStatus]:
        return [self.storage.load_page('b1', f'p{n}').status for n in (1, 2, 3)]

    async def write_all(self) -> None:
        await self.engine.resume_book(book_id='b1')
        async with asyncio.timeout(20):
            while (runtime := self.engine._runtimes.get('b1')) and runtime.worker:
                await asyncio.sleep(0.01)


class AnEmptyAccount(AThreeChapterBook):
    async def test_the_book_stops_at_once_and_says_why(self):
        self.answer_with(no_balance())
        await self.write_all()

        book = self.storage.load_book('b1')
        self.assertEqual(BookStatus.PAUSED, book.status)
        self.assertEqual(EMPTY_ACCOUNT, book.metadata['pause_reason'])
        self.assertEqual([PageStatus.ERROR, PageStatus.PENDING, PageStatus.PENDING], self.statuses())
        blocks = self.storage.load_page('b1', 'p1').blocks
        # Asking twice for one block would be in vain.
        self.assertEqual(len(blocks), self.asked)
        self.assertEqual({EMPTY_ACCOUNT}, {block.metadata['failure']['reason'] for block in blocks})

    async def test_a_paid_account_finishes_it(self):
        self.answer_with(no_balance())
        await self.write_all()
        self.answer_with(None)
        await self.write_all()
        self.assertEqual([PageStatus.READY] * 3, self.statuses())
        self.assertNotIn('pause_reason', self.storage.load_book('b1').metadata)

    async def test_who_goes_on_while_the_pause_is_still_ending_is_not_stopped_by_it(self):
        self.answer_with(no_balance())
        halted = asyncio.Event()
        halt = self.engine._halt_compilation

        async def slowly(book_id: str) -> None:
            halted.set()
            await asyncio.sleep(0.2)
            await halt(book_id)

        with mock.patch.object(self.engine, '_halt_compilation', slowly):
            await self.engine.resume_book(book_id='b1')
            async with asyncio.timeout(20):
                await halted.wait()
        # The page shows the pause already. The reader has paid and presses Continue.
        self.assertEqual(BookStatus.PAUSED, self.storage.load_book('b1').status)
        self.answer_with(None)
        await self.write_all()
        self.assertEqual([PageStatus.READY] * 3, self.statuses())
        self.assertEqual(BookStatus.READY, self.storage.load_book('b1').status)

    async def test_a_chapter_that_was_half_written_gets_the_parts_it_lacks(self):
        first, second = [self.writers[kind] for kind in list(self.writers)[:2]]
        blocks = [Block(id='k1', type=first.block_type), Block(id='k2', type=second.block_type)]
        self.storage.save_page(self.storage.load_page('b1', 'p1').model_copy(update={'blocks': blocks}))
        second.error = no_balance()
        await self.write_all()
        # The account ran empty in the middle: the next chapter has nothing to expect.
        self.assertEqual([PageStatus.PARTIAL, PageStatus.PENDING, PageStatus.PENDING], self.statuses())
        self.assertEqual(BookStatus.PAUSED, self.storage.load_book('b1').status)
        before = self.storage.load_page('b1', 'p1').blocks[0].payload

        first.written.clear()
        second.error = None
        await self.write_all()
        self.assertEqual([PageStatus.READY] * 3, self.statuses())
        self.assertEqual(before, self.storage.load_page('b1', 'p1').blocks[0].payload)
        self.assertNotIn('k1', [ctx.block.id for ctx in first.written])

    async def test_a_part_that_failed_by_itself_does_not_stop_the_book(self):
        first, second = [self.writers[kind] for kind in list(self.writers)[:2]]
        blocks = [Block(id='k1', type=first.block_type), Block(id='k2', type=second.block_type)]
        self.storage.save_page(self.storage.load_page('b1', 'p1').model_copy(update={'blocks': blocks}))
        second.error = base.GenerationFailure('LLM returned no visible text content.')
        await self.write_all()
        self.assertEqual(PageStatus.PARTIAL, self.statuses()[0])
        self.assertNotEqual(BookStatus.PAUSED, self.storage.load_book('b1').status)

    async def test_a_busy_service_gets_a_second_chapter(self):
        self.answer_with(busy())
        await self.write_all()
        self.assertEqual([PageStatus.ERROR, PageStatus.ERROR, PageStatus.PENDING], self.statuses())
        self.assertEqual(
            'The model service is busy. Wait a moment and try again.',
            self.storage.load_book('b1').metadata['pause_reason'])

    async def test_a_chapter_is_planned_when_the_account_is_paid(self):
        self.engine.compiler.architect = page_planner.SectionArchitect(phase=1, llm_enabled=True)
        plan = {'blocks': [{'type': 'callout', 'focus': '只讲活化能'}]}
        with mock.patch.object(page_planner, 'llm_json', side_effect=no_balance()):
            await self.write_all()
        self.assertEqual([], self.storage.load_page('b1', 'p1').blocks)
        self.assertEqual(EMPTY_ACCOUNT, self.storage.load_book('b1').metadata['pause_reason'])
        self.assertEqual(0, self.asked)

        with mock.patch.object(page_planner, 'llm_json', mock.AsyncMock(return_value=plan)):
            await self.write_all()
        written = self.storage.load_page('b1', 'p1').blocks
        self.assertIn('只讲活化能', [block.params.get('focus') for block in written])


def the_app() -> FastAPI:
    app = FastAPI()
    app.include_router(book_router.router, prefix='/api')
    app.include_router(book_router.ws_router, prefix='/ws')
    return app


class AStepThatFailedCanBeTakenAgain(books.ABook):
    """The page takes the steps of a new book over its socket, and knows only the revision it saw last."""

    def setUp(self):
        super().setUp()
        draft = self.storage.load_book('b1')
        draft.proposal, draft.revision = BookProposal(title='酶学', estimated_chapters=6), 4
        self.storage.save_book(draft)
        resolved = ResolvedBook(
            engine=self.engine, source='own', permission='edit', can_edit=True, can_delete=True, learning=self.storage)
        self.enterContext(mock.patch.object(book_router, '_resolve_book_or_404', lambda _id, **_: resolved))
        self.enterContext(mock.patch.object(
            self.engine, '_explore_sources', mock.AsyncMock(return_value=(None, None))))
        self.client = self.enterContext(TestClient(the_app()))

    def told(self, **command) -> dict:
        with self.client.websocket_connect('/ws/books') as page:
            page.send_json({'book_id': 'b1', 'expected_revision': 4, **command})
            while (answer := page.receive_json())['type'] not in ('error', f"{command['type']}_result"):
                pass
        return answer

    def test_the_outline_after_the_account_was_paid(self):
        mine = {'title': '我改过的书名', 'scope': '只到竞争性抑制', 'estimated_chapters': 3}
        outline = Spine(book_id='b1', chapters=[Chapter(id='c1', title='酶')])
        planner = SimpleNamespace(synthesize=mock.AsyncMock(side_effect=[no_balance(), outline]))
        with mock.patch.object(engine_module, 'SpineSynthesizer', return_value=planner):
            refused = self.told(type='confirm_proposal', proposal=mine)
            self.assertEqual((EMPTY_ACCOUNT, 502), (refused['content'], refused['status']))
            kept = self.storage.load_book('b1')
            # What the learner wrote is there also after a visit to the settings.
            self.assertEqual((4, '我改过的书名', 3), (kept.revision, kept.title, kept.proposal.estimated_chapters))
            done = self.told(type='confirm_proposal', proposal=mine)
        self.assertEqual(('confirm_proposal_result', 5), (done['type'], done.get('book_revision')), done)
        self.assertEqual(BookStatus.SPINE_READY, self.storage.load_book('b1').status)

    def test_every_step_of_the_socket(self):
        for command, step in (
            ({'type': 'confirm_spine', 'auto_compile': False}, 'confirm_spine'),
            ({'type': 'regenerate_block', 'page_id': 'p1', 'block_id': 'x'}, 'regenerate_block'),
        ):
            with self.subTest(step), mock.patch.object(self.engine, step, mock.AsyncMock(side_effect=OSError('locked'))):
                self.assertEqual('error', self.told(**command)['type'])
                self.assertEqual(4, self.storage.load_book('b1').revision)

    def test_what_cannot_be_read_changes_nothing(self):
        self.assertEqual('error', self.told(type='confirm_proposal', proposal={'estimated_chapters': 'viele'})['type'])
        self.assertEqual('error', self.told(type='confirm_spine', spine={'chapters': 'keine'})['type'])
        for step, body in (('proposal', {'estimated_chapters': 'viele'}), ('spine', {'chapters': 'keine'})):
            answer = self.client.post(f'/api/books/confirm-{step}', json={'book_id': 'b1', step: body})
            self.assertEqual(400, answer.status_code, answer.text)
        self.assertEqual(4, self.storage.load_book('b1').revision)


class WhatThePageHears(unittest.TestCase):
    def test_a_book_that_could_not_be_planned(self):
        engine = SimpleNamespace(create_book=mock.AsyncMock(side_effect=no_balance()))
        with mock.patch.object(book_router, 'get_book_engine', return_value=engine), \
                mock.patch.object(book_router, 'can_create_book', return_value=True), \
                TestClient(the_app()) as client:
            answer = client.post('/api/books', json={'user_intent': '酶学入门'})
            with client.websocket_connect('/ws/books') as page:
                page.send_json({'type': 'create', 'user_intent': '酶学入门'})
                told = page.receive_json()
                while told['type'] != 'error':
                    told = page.receive_json()
        self.assertEqual(502, answer.status_code)
        self.assertEqual({'code': 'model_rate_or_quota_limit', 'message': EMPTY_ACCOUNT}, answer.json()['detail'])
        self.assertEqual((EMPTY_ACCOUNT, 502), (told['content'], told.get('status')))


if __name__ == '__main__':
    unittest.main()
