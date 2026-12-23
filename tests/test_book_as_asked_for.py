"""A book is written the way it was asked for (ADR 0109).

The learner's own words, one length for a whole chapter, a story told once from its
beginning to its end, and every word of the app in the language of the book. The engine,
the compiler, the planner and the writers are real. Only the model is replaced, by its
replies.
"""
from __future__ import annotations

import asyncio
from contextlib import nullcontext
import json
from pathlib import Path
import re
import string
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'upstream' / 'DeepTutor'))

from deeptutor.book import engine as engine_module, estimate  # noqa: E402
from deeptutor.book.agents import page_planner  # noqa: E402
from deeptutor.book.agents.ideation_agent import IdeationAgent  # noqa: E402
from deeptutor.book.agents.page_planner import SectionArchitect  # noqa: E402
from deeptutor.book.agents.spine_synthesizer import SpineSynthesizer  # noqa: E402
from deeptutor.book.blocks import _llm_writer, base  # noqa: E402
from deeptutor.book.blocks._prompts import load_book_prompts  # noqa: E402
from deeptutor.book.brief import BookBrief, is_long, words_about  # noqa: E402
from deeptutor.book.compiler import CompilerOptions  # noqa: E402
from deeptutor.book.engine import BookEngine  # noqa: E402
from deeptutor.book.fixed_words import fixed_words  # noqa: E402
from deeptutor.book.inputs import BookInputs, build_book_inputs  # noqa: E402
from deeptutor.book.lengths import Length, length_of, says_a_number  # noqa: E402
from deeptutor.book.models import (  # noqa: E402
    Block, BlockStatus, BlockType, Book, BookProposal, Chapter, ContentType, Page, PageStatus, Spine)
from deeptutor.book.storage import BookStorage  # noqa: E402
from tests.test_book_generation import Paths  # noqa: E402

WISH = 'この短編を六章の本にする。見出しと順番は変えない。各章600〜800字。'
SECTION, TEXT, QUIZ = BlockType.SECTION, BlockType.TEXT, BlockType.QUIZ


def characters(count: int, letter: str = '字') -> str:
    return letter * count


class Model:
    """Answers from *replies* in their order, then with *usual*, and remembers what it was asked."""

    def __init__(self, *replies: object, usual: str = '本文。') -> None:
        self.replies, self.usual = list(replies), usual
        self.asked: list[str] = []

    async def __call__(self, *, user_prompt: str, system_prompt: str, outcome=None, **_more) -> str:
        self.asked.append(user_prompt)
        reply = self.replies.pop(0) if self.replies else self.usual
        if isinstance(reply, Exception):
            raise reply
        return reply if isinstance(reply, str) else json.dumps(reply, ensure_ascii=False)


class WithAModel(unittest.TestCase):
    def setUp(self):
        self.model = Model()
        self.patched(mock.patch.object(_llm_writer, 'llm_text', self.asks))

    async def asks(self, **request) -> str:
        return await self.model(**request)

    def patched(self, *patches) -> None:
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)


class HowLongATextIs(unittest.TestCase):
    def test_a_length_as_models_and_learners_write_it(self):
        for value, wanted in (([600, 800], [600, 800]), ('600-800字', [600, 800]), ('1,200 words', [1200, 1200]),
                              (700, [700, 700]), ({'from': 600, 'to': 800}, [600, 800]), ([800, 600], [600, 800]),
                              ([0, 800], [0, 800]), ([600, None], [600, 0]), ('600-0', [600, 0])):
            with self.subTest(value=value):
                self.assertEqual(Length.read(value).row, wanted)
        for value in (None, '', 'null', [], [0, 0], [None, None], 3, [3, 5], True, {}, '短一点', [10 ** 7, 0]):
            with self.subTest(value=value):
                self.assertIsNone(Length.read(value))

    def test_readers_count_characters_or_words(self):
        text = '## 酶\n\n**酶**降低活化能，见 [第 3 页](a.pdf)。\n\n- $v = K_m$\n- ATP 供能'
        # Neither the heading nor the marks; a Latin word is one, as in every word processor.
        self.assertEqual(length_of(text, 'zh'), len('酶降低活化能，见第x页。x=xx供能'))
        self.assertEqual(length_of('# T\n\nFour *plain* English words.', 'en'), 4)
        self.assertEqual(length_of('郵便局は 七分だけ\n開く。', 'ja'), len('郵便局は七分だけ開く。'))

    def test_the_parts_share_one_length_and_the_middle_is_the_goal(self):
        whole = Length(600, 800)
        self.assertEqual((whole.goal, whole.share(350)), (700, Length(300, 400)))
        self.assertEqual((Length(0, 800).goal, Length(600, 0).goal, Length(700, 700).goal), (720, 660, 700))

    def test_what_is_outside_and_what_is_about_right(self):
        self.assertEqual([Length(600, 800).missed_by(count) for count in (590, 600, 800, 950)], [10, 0, 0, 150])
        self.assertEqual([Length(700, 700).missed_by(count) for count in (629, 630, 770, 771)], [1, 0, 0, 1])
        self.assertEqual((Length(0, 800).missed_by(20), Length(600, 0).missed_by(9000)), (0, 0))

    def test_a_prompt_says_it_in_its_own_words(self):
        said = [Length(*row).told(code) for row, code in (
            ((600, 800), 'ja'), ((600, 800), 'zh'), ((0, 500), 'en'), ((500, 0), 'zh'), ((700, 700), 'en'))]
        self.assertEqual(said, ['600 to 800 characters', '600 到 800 字', 'at most 500 words', '不少于 500 字',
                                'about 700 words'])

    def test_a_request_without_a_number_asks_for_no_length(self):
        self.assertTrue(all(map(says_a_number, ('各章600字', '每章八百字', 'five hundred words'))))
        self.assertFalse(says_a_number('教我酶动力学，不要太长'))


class WhatTheProposalSays(unittest.TestCase):
    """The learner sees the length before anything is written, and may change it."""

    def proposal(self, intent: str, **reply) -> BookProposal:
        context = SimpleNamespace(user_intent=intent)
        return IdeationAgent._coerce_proposal({'title': '七分だけの郵便局', 'estimated_chapters': 6, **reply}, context)

    def test_the_length_the_learner_named(self):
        self.assertEqual(self.proposal(WISH, chapter_length=[600, 800]).chapter_length, [600, 800])

    def test_a_length_that_nobody_named_is_not_kept(self):
        self.assertIsNone(self.proposal('短い話を本にする', chapter_length=[600, 800]).chapter_length)
        self.assertIsNone(self.proposal(WISH, chapter_length=None).chapter_length)

    def test_a_book_from_before_has_none(self):
        self.assertIsNone(BookProposal.model_validate({'title': 'x', 'estimated_chapters': 3}).chapter_length)

    def test_the_estimate_follows_it(self):
        usual, short = estimate.chapter_basis('deep'), estimate.chapter_basis('deep', length=Length(600, 800))
        for kind in ('theory', 'history', 'practice', 'concept', 'derivation'):
            with self.subTest(kind):
                self.assertEqual(short[kind]['words'], 700)
                self.assertGreater(usual[kind]['words'], 3000)
                self.assertLessEqual(short[kind]['seconds'], usual[kind]['seconds'])
        # What is one English word is about two characters in Japanese.
        self.assertEqual(estimate.chapter_basis(language='ja')['theory']['words'],
                         2 * estimate.chapter_basis(language='en')['theory']['words'])
        self.assertEqual(estimate.chapter_basis(length=Length(600, 800))['overview']['words'], 0)


class WhatIsMeantForTheAuthor(unittest.TestCase):
    """The contents of a book said "1200 to 1500 characters, no quiz": a wish had no place of its own."""

    NOTES = '每章 600 到 800 字，章末两道计算题'

    def outline(self, *replies: dict) -> Spine:
        answers = list(replies)

        class Planner(SpineSynthesizer):
            def __init__(self):
                self.language, self.max_rounds, self.critique_enabled = 'zh', 2, True

            def get_prompt(self, key, *_args):
                return load_book_prompts('spine_synthesizer', 'zh').get(key)

            async def _ask(self, *, read, **_kwargs):
                return read(json.dumps(answers.pop(0), ensure_ascii=False))

        return asyncio.run(Planner().synthesize(book_id='b1', proposal=BookProposal(title='酶'), exploration=None))

    def test_it_goes_from_the_outline_to_the_one_who_plans_the_chapter(self):
        draft = {'chapters': [{'title': '酶', 'summary': '酶怎样加快反应。', 'author_notes': self.NOTES}]}
        better = {'chapters': [{'title': '酶', 'summary': '酶怎样加快反应，怎样被抑制。'}]}
        chapter = self.outline(draft, {'verdict': 'revise', 'issues': [{'detail': '没有写抑制'}]}, better).chapters[0]
        # The revision did not repeat the notes.
        self.assertEqual((chapter.summary, chapter.author_notes), ('酶怎样加快反应，怎样被抑制。', self.NOTES))
        for language in ('zh', 'en'):
            _, template = page_planner._architect_prompts(language)
            self.assertIn(self.NOTES, page_planner._architect_user_prompt(
                chapter=chapter, language=language, user_template=template))

    def test_a_revision_can_take_it_back_and_an_old_outline_has_none(self):
        draft = {'chapters': [{'title': '酶', 'author_notes': self.NOTES}]}
        better = {'chapters': [{'title': '酶', 'author_notes': ''}]}
        self.assertEqual(self.outline(draft, {'verdict': 'revise', 'issues': [{'detail': '不对'}]}, better)
                         .chapters[0].author_notes, '')
        self.assertEqual(Chapter.model_validate({'title': '酶'}).author_notes, '')

    def test_every_step_of_the_outline_knows_the_place(self):
        for language in ('zh', 'en'):
            prompts = load_book_prompts('spine_synthesizer', language)
            for step in ('draft_system', 'critique_system', 'revise_system'):
                self.assertIn('``author_notes``', prompts[step], (language, step))


class HowAChapterIsPlanned(WithAModel):
    def setUp(self):
        super().setUp()
        self.chapters = [Chapter(id=f'c{at}', title=title) for at, title in enumerate(['鍵の音', '七分間', '返事'])]

    def brief(self, request: str = WISH, *, at: int = 1, **more) -> BookBrief:
        return BookBrief.of(self.chapters[at], language='ja', request=request, chapters=self.chapters, **more)

    def planned(self, *blocks: dict, brief: BookBrief | None = None, **reply) -> list[Block]:
        self.model.replies = [{'blocks': list(blocks), **reply}]
        return asyncio.run(SectionArchitect(phase=2).plan_blocks_async(
            self.chapters[1], language='ja', depth='deep', brief=brief or self.brief()))

    @staticmethod
    def lengths(blocks: list[Block]) -> list[int]:
        return [block.params['target_words'] for block in blocks if block.type in (SECTION, TEXT)]

    def test_the_plan_is_made_from_the_words_of_the_learner(self):
        self.planned({'type': 'section'}, brief=self.brief(level='小学生', length=[600, 800]))
        asked = self.model.asked[0]
        for part in (WISH, '小学生', '- 鍵の音\n→ 七分間\n- 返事', '600 to 800 characters', 'chapter_length', 'runs_on'):
            self.assertIn(part, asked)

    def test_a_book_without_wishes_is_planned_as_before(self):
        brief = BookBrief(language='ja')
        self.assertEqual(brief.for_plan() + brief.for_block(), '')
        blocks = self.planned({'type': 'section', 'target_words': 9, 'params': {'target_words': 1200},
                               'transition_in': '次へ'}, runs_on=True, chapter_length=[600, 800], brief=brief)
        # A model that names a length nobody asked for is not believed.
        self.assertEqual((self.lengths(blocks), blocks[0].metadata), ([1920], {'transition_in': '次へ'}))
        self.assertNotIn('length', blocks[0].params)

    def test_all_parts_of_a_chapter_share_its_length(self):
        blocks = self.planned(
            {'type': 'section', 'params': {'target_words': 1200}}, {'type': 'figure'},
            {'type': 'section', 'params': {'target_words': 1600}}, {'type': 'section', 'params': {'target_words': 800}},
            {'type': 'quiz', 'transition_in': '確かめよう'}, chapter_length=[600, 800])
        self.assertAlmostEqual(sum(self.lengths(blocks)), 700, delta=3)
        self.assertEqual([block.type for block in blocks], [SECTION, BlockType.FIGURE, SECTION, SECTION, QUIZ])
        self.assertAlmostEqual(sum(block.params['length'][1] for block in blocks if block.type == SECTION), 800, delta=3)
        # The sentences between the blocks are text too.
        self.assertEqual(blocks[-1].metadata, {})

    def test_the_confirmed_length_counts_where_the_plan_names_none(self):
        blocks = self.planned({'type': 'section'}, brief=self.brief(length=[1000, 1200]))
        self.assertEqual((self.lengths(blocks), blocks[0].params['length']), ([1100], [1000, 1200]))
        one = self.planned({'type': 'section'}, chapter_length=[300, 400], brief=self.brief(length=[1000, 1200]))
        self.assertEqual(self.lengths(one), [350])

    def test_a_short_chapter_has_few_pieces_and_loses_nothing_that_was_planned(self):
        blocks = self.planned(*({'type': 'section', 'focus': f'場面{at}'} for at in range(1, 6)), chapter_length=[400, 500])
        self.assertEqual([block.params['focus'] for block in blocks], ['場面1', '場面2\n場面3\n場面4\n場面5'])
        self.assertAlmostEqual(sum(self.lengths(blocks)), 450, delta=2)

    def test_a_chapter_that_is_one_text_gets_no_section_on_top(self):
        story = self.planned({'type': 'text', 'title': 'はじめに', 'focus': '鍵が鳴る'}, runs_on=True)
        self.assertEqual([(block.type, block.title, block.params['runs_on']) for block in story], [(TEXT, '', True)])

    def test_a_story_has_only_the_headings_that_the_learner_wrote(self):
        def title(written, asked, chapter='鍵の音'):
            block = Block(type=TEXT, title=written, params={'chapter_title': chapter})
            brief = BookBrief(language='ja', request=asked)
            return page_planner._as_asked([block], brief, wanted=None, runs_on=True)[0].title

        for asked in ('小見出しは「冬の匂い」にする。', '一　冬の匂い\n朝、澪は目を覚ました。', '### 冬の匂い\n', '2. 冬の匂い\n', '冬の匂い'):
            self.assertEqual(title('冬の匂い', asked), '冬の匂い', asked)
        # Words of the running text are no heading, and the chapter's own title is there already.
        self.assertEqual(title('冬の匂い', 'ひと口かじると、冬の匂いがした。'), '')
        self.assertEqual(title('鍵の音', '一　鍵の音\n鍵が鳴った。', chapter='一 鍵の音'), '')

    def test_a_long_text_becomes_a_section_that_can_be_planned(self):
        blocks = self.planned({'type': 'text'}, chapter_length=[3000, 3000])
        self.assertEqual((blocks[0].type, self.lengths(blocks)), (SECTION, [3000]))
        story = self.planned({'type': 'text'}, chapter_length=[1500, 1500], runs_on=True)
        self.assertEqual(story[0].type, TEXT)

    def test_the_fixed_plan_keeps_the_length_too(self):
        self.model.replies = [RuntimeError('offline')]
        with self.assertLogs(page_planner.logger, 'WARNING'):
            blocks = asyncio.run(SectionArchitect(phase=2).plan_blocks_async(
                self.chapters[1], language='ja', brief=self.brief(length=[600, 800])))
        self.assertAlmostEqual(sum(self.lengths(blocks)), 700, delta=3)

    def test_what_stands_in_the_middle_of_a_long_manuscript(self):
        middle = '七分間の場面で切手が一枚だけ残る。'
        text = '見出しは変えない。\n' + '前の話。' * 6000 + middle + '後の話。' * 6000 + '\n各章600〜800字。'
        said = words_about(text, '七分間 切手', language='ja')
        for part in ('見出しは変えない。', middle, '各章600〜800字。'):
            self.assertIn(part, said)
        self.assertLess(len(said), len(text) / 3)
        self.assertEqual(words_about(f' {WISH} ', '七分間', language='ja'), WISH)


class HowAChapterIsWritten(WithAModel):
    def setUp(self):
        super().setUp()
        self.chapter = Chapter(id='c1', title='七分間', learning_objectives=['切手の行方'])

    def written(self, kind: BlockType, *, blocks: tuple[Block, ...] = (), behind: tuple[Block, ...] = (),
                language: str = 'ja', request: str = WISH, before: str = '', **params) -> Block:
        block = Block(type=kind, params=params)
        brief = BookBrief(language=language, request=request, before=before)
        page = Page(book_id='b1', chapter_id='c1', blocks=[*blocks, block, *behind])
        return asyncio.run(base.get_block_registry().get(kind).generate(base.BlockContext(
            book_id='b1', chapter=self.chapter, page=page, block=block, language=language, brief=brief)))

    def test_every_writer_reads_the_words_of_the_learner(self):
        from deeptutor.agents.visualize.models import VisualizationAnalysis

        async def draw(_self, *, user_input, history_context, render_mode):
            self.model.asked.append(history_context)
            return (VisualizationAnalysis(render_type='svg', description='', caption=''),
                    SimpleNamespace(optimized_code='<svg/>', changed=False, review_notes=''))

        class Questions:
            def __init__(_self, **_kwargs):
                pass

            async def run(_self, *, user_message, **_kwargs):
                self.model.asked.append(user_message)
                return {'summary': {'results': [{'qa_pair': {'question': '何分か。'}}]}}

        config = SimpleNamespace(api_key='', base_url='', api_version='', model='m', max_tokens=None, context_window=None)
        self.patched(mock.patch('deeptutor.agents.visualize.pipeline.VisualizePipeline.__init__', lambda *_a, **_k: None),
                     mock.patch('deeptutor.agents.visualize.pipeline.VisualizePipeline.draw', draw),
                     mock.patch('deeptutor.agents.question.pipeline.QuestionPipeline', Questions),
                     mock.patch('deeptutor.services.llm.config.get_llm_config', lambda: config))
        replies = {BlockType.FLASH_CARDS: {'cards': [{'front': '表', 'back': '裏'}]},
                   BlockType.TIMELINE: {'events': [{'date': '1913', 'title': '開局'}]},
                   BlockType.CODE: {'language': 'python', 'code': 'print(1)', 'explanation': '一'},
                   BlockType.DEEP_DIVE: {'suggestions': [{'topic': '切手', 'rationale': '理由'}]}}
        # No model writes the first two, and an animation needs Manim, which the app does not have.
        others = {BlockType.USER_NOTE, BlockType.CONCEPT_GRAPH, BlockType.ANIMATION}
        for kind in set(base.get_block_registry().types()) - others:
            with self.subTest(kind.value):
                self.model.asked = []
                self.model.replies = [replies[kind]] if kind in replies else []
                block = self.written(kind, focus='切手が一枚残る')
                self.assertEqual(block.status, BlockStatus.READY, block.error)
                self.assertTrue(self.model.asked)
                for asked in self.model.asked:
                    self.assertIn(WISH, asked)
                self.assertNotIn(WISH, json.dumps(block.payload, ensure_ascii=False))

    def test_a_short_section_is_one_text_without_a_plan(self):
        self.model.replies = [characters(700)]
        block = self.written(SECTION, length=[600, 800], target_words=700)
        self.assertEqual((block.status, len(self.model.asked), block.metadata['length']), (BlockStatus.READY, 1, 700))
        self.assertIn('600 to 800 characters', self.model.asked[0])
        self.assertEqual([part['heading'] for part in block.payload['subsections']], [''])

    def test_a_text_of_the_wrong_length_is_written_once_more(self):
        self.model.replies = [characters(2834), characters(780)]
        block = self.written(TEXT, length=[600, 800])
        self.assertEqual((len(self.model.asked), block.metadata['length']), (2, 780))
        for part in ('2834 characters', '600 to 800 characters', 'Shorten', WISH, characters(2834)):
            self.assertIn(part, self.model.asked[1])
        # Of two that miss it, the better one is kept, and nobody asks a third time.
        self.model = Model(characters(500), characters(300))
        block = self.written(TEXT, length=[600, 800])
        self.assertEqual((len(self.model.asked), block.metadata['length']), (2, 500))
        self.assertIn('Extend', self.model.asked[1])

    def test_a_length_that_nobody_asked_for_is_not_checked(self):
        self.model.replies = [characters(2834)]
        self.written(TEXT)
        self.assertEqual(len(self.model.asked), 1)

    def test_the_parts_of_a_section_add_up_and_know_each_other(self):
        self.model.replies = [{'intro': characters(50), 'key_takeaway': characters(50), 'subsections': [
            {'heading': '開く', 'focus': '鍵を開ける', 'target_words': 900}, {'heading': '数える', 'target_words': 900},
            {'heading': '閉じる', 'target_words': 1800}]}]
        block = self.written(SECTION, length=[1000, 1200], target_words=1100, blocks=(
            Block(type=TEXT, title='前置き', params={'focus': '郵便局の紹介'}),))
        parts = block.payload['subsections']
        self.assertEqual([part['target_words'] for part in parts], [250, 250, 500])
        plan, *asked = self.model.asked
        self.assertIn('- [text] 前置き: 郵便局の紹介', plan)
        self.assertIn('about 1100 characters', plan)
        first = next(prompt for prompt in asked if '→ 開く' in prompt)
        self.assertIn('→ 開く: 鍵を開ける\n- 数える\n- 閉じる', first)
        self.assertIn('227 to 273 characters', first)

    def test_a_story_goes_on_where_it_stopped(self):
        """Four of five parts of one chapter began with the same sentence (issue 79)."""
        self.model.replies = [
            {'intro': '導入', 'key_takeaway': '要点', 'subsections': [
                {'heading': '一', 'focus': '鍵を開けて中へ', 'target_words': 1200},
                {'heading': '二', 'focus': '棚を片づけて帰る', 'target_words': 1200}]},
            '鍵が鳴った。' + characters(1190), '棚は空になった。' + characters(1190)]
        earlier = Block(type=TEXT, status=BlockStatus.READY, payload={'body': '雨の朝だった。'})
        later = Block(type=TEXT, status=BlockStatus.READY, payload={'body': '翌朝、手紙が届く。'})
        block = self.written(SECTION, length=[2400, 2400], runs_on=True, blocks=(earlier,), behind=(later,),
                             before='前の章はここで終わる。')
        plan, first, second = self.model.asked
        self.assertIn('one continuous text', plan)
        for asked in (first, second):
            for part in ('前の章はここで終わる。', '雨の朝だった。', '翌朝、手紙が届く。'):
                self.assertIn(part, asked)
        self.assertNotIn('鍵が鳴った。', first)
        self.assertIn('鍵が鳴った。', second)
        self.assertIn('- 鍵を開けて中へ\n→ 棚を片づけて帰る', second)
        payload = block.payload
        self.assertEqual((payload['intro'], payload['key_takeaway'], [part['heading'] for part in payload['subsections']]),
                         ('', '', ['', '']))

    def test_a_story_with_a_hole_is_not_kept(self):
        self.model = Model({'subsections': [{'focus': '一', 'target_words': 5}, {'focus': '二', 'target_words': 5}]},
                           '鍵が鳴った。', '', '')
        block = self.written(SECTION, target_words=3000, runs_on=True)
        self.assertEqual(block.status, BlockStatus.ERROR)

    def test_a_section_with_an_unusable_plan_is_still_written(self):
        for plan in ('{}', {'subsections': [{'heading': '一つだけ'}]}, {'subsections': '？'}):
            with self.subTest(plan=plan):
                self.model = Model(plan, usual='本文が続く。')
                block = self.written(SECTION, target_words=1800, focus='切手')
                self.assertEqual((block.status, [part['body'] for part in block.payload['subsections']]),
                                 (BlockStatus.READY, ['本文が続く。']))

    def test_the_title_of_the_page_does_not_stand_there_twice(self):
        self.model.replies = ['# 七分間\n\n鍵が鳴った。']
        self.assertEqual(self.written(TEXT).payload['body'], '鍵が鳴った。')
        self.model.replies = ['## 朝\n\n鍵が鳴った。']
        self.assertEqual(self.written(TEXT).payload['body'], '## 朝\n\n鍵が鳴った。')


class AWholeBook(unittest.IsolatedAsyncioTestCase):
    """From the proposal that was confirmed to the pages of two chapters."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix='book-as-asked-')
        self.addCleanup(folder.cleanup)
        self.storage = BookStorage(path_service=Paths(Path(folder.name)))
        self.model = Model()
        for patch in (mock.patch.object(engine_module, 'book_model_scope', lambda *_a, **_k: nullcontext(None)),
                      mock.patch.object(_llm_writer, 'llm_text', self.asks)):
            patch.start()
            self.addCleanup(patch.stop)
        self.engine = BookEngine(storage=self.storage, compiler_options=CompilerOptions(
            phase=2, architect_llm_enabled=True))
        chapters = [Chapter(id='c0', title='読み方', content_type=ContentType.OVERVIEW, page_ids=['p0'], order=0),
                    Chapter(id='c1', title='鍵の音', page_ids=['p1'], order=1),
                    Chapter(id='c2', title='七分間', page_ids=['p2'], order=2)]
        self.storage.save_book(Book(id='b1', title='七分だけの郵便局', language='ja', proposal=BookProposal(
            title='七分だけの郵便局', target_level='小学生', chapter_length=[600, 800])))
        self.storage.save_inputs('b1', BookInputs(user_intent=WISH, language='ja'))
        self.storage.save_spine(Spine(book_id='b1', chapters=chapters))
        for chapter in chapters[1:]:
            self.storage.save_page(Page(
                id=chapter.page_ids[0], book_id='b1', chapter_id=chapter.id, title=chapter.title, order=chapter.order))

    async def asks(self, **request) -> str:
        return await self.model(**request)

    async def test_two_chapters_of_a_story(self):
        plan = {'runs_on': True, 'chapter_length': [600, 800], 'blocks': [
            {'type': 'text', 'focus': '鍵を開ける', 'params': {'target_words': 300}},
            {'type': 'text', 'focus': '切手を数える', 'params': {'target_words': 400}}]}
        self.model = Model(plan, '雨の朝。' + characters(296), '切手は三枚。' + characters(394),
                           plan, '七分が始まる。' + characters(293), '時計が止まる。' + characters(393))
        first = await self.engine.compile_page(book_id='b1', page_id='p1')
        second = await self.engine.compile_page(book_id='b1', page_id='p2')
        for page in (first, second):
            self.assertEqual((page.status, [block.type for block in page.blocks]), (PageStatus.READY, [TEXT, TEXT]))
            self.assertTrue(600 <= sum(block.metadata['length'] for block in page.blocks) <= 800)
        # No outlines, no sentences between the blocks, no second versions.
        self.assertEqual(len(self.model.asked), 6)
        plan_1, one, two, plan_2, three, four = self.model.asked
        for asked in self.model.asked:
            self.assertIn(WISH, asked)
            self.assertIn('小学生', asked)
        self.assertIn('→ 鍵の音\n- 七分間', plan_1)
        self.assertNotIn('読み方', plan_1)
        self.assertNotIn('How the previous chapter ends', one)
        self.assertIn('雨の朝。', two)
        self.assertIn('How the previous chapter ends', three)
        self.assertIn('七分が始まる。', four)

    async def test_the_page_that_explains_the_book_speaks_its_language(self):
        spine = self.storage.load_spine('b1')
        spine.chapters = spine.chapters[1:]
        spine.chapters[0].author_notes = '計算問題は二問'
        await self.engine.confirm_spine(book_id='b1', edited_spine=spine, auto_compile=False)
        guide = next(page for page in self.storage.list_pages('b1') if page.content_type == ContentType.OVERVIEW)
        said = json.dumps(guide.model_dump(mode='json'), ensure_ascii=False)
        for part in ('この本の読み方', '全2章', '章の一覧', '鍵の音', '七分間'):
            self.assertIn(part, said)
        self.assertNotIn('計算問題は二問', said)
        for text in (guide.title, *guide.learning_objectives, *(block.title for block in guide.blocks)):
            self.assertNotRegex(text, r'[A-Za-z]{3}')


class TheWordsOfTheApp(unittest.TestCase):
    """What the app itself writes into a book is in the book's language (issue 78)."""

    def test_every_language_of_a_book_has_all_of_them(self):
        from deeptutor.services.prompt.language import normalize_language

        codes = re.findall(r"code: '([\w-]+)'", (ROOT / BOOK_CREATOR).read_text(encoding='utf-8'))
        self.assertGreater(len(codes), 5)
        english = fixed_words('en')
        for code in set(codes) - {'auto'}:
            with self.subTest(code):
                words = fixed_words(code)
                self.assertEqual(shape(words), shape(english))
                if not normalize_language(code).startswith('en'):
                    self.assertNotEqual(words['guide']['intro_body'], english['guide']['intro_body'])

    def test_a_language_without_a_file(self):
        self.assertIs(fixed_words('pt-BR'), fixed_words('pt'))
        for code in (None, '', 'xx', '../../secrets', 'nl'):
            with self.subTest(code=code):
                self.assertIs(fixed_words(code), fixed_words('en'))

    def test_a_box_and_an_export_of_a_japanese_book(self):
        from deeptutor.book.blocks.callout import CalloutGenerator
        from deeptutor.book.export import render_block

        async def text(**_request):
            return '七分しか開かない。'

        page = Page(book_id='b1', blocks=[Block(type=BlockType.CALLOUT, params={'variant': 'common_pitfall'})])
        with mock.patch.object(_llm_writer, 'llm_text', text):
            block = asyncio.run(CalloutGenerator().generate(base.BlockContext(
                book_id='b1', chapter=Chapter(title='七分間'), page=page, block=page.blocks[0], language='ja')))
        self.assertEqual(block.payload['label'], 'よくある誤解')
        cards = Block(type=BlockType.FLASH_CARDS, status=BlockStatus.READY,
                      payload={'cards': [{'front': '何分か', 'back': '七分'}]})
        said = render_block(cards, language='ja')
        self.assertIn('表', said)
        self.assertNotIn('Front', said)


class APastedManuscript(unittest.IsolatedAsyncioTestCase):
    async def test_a_long_one_is_read_like_a_file(self):
        story = '雨の朝、郵便局が開いた。' * 1500
        self.assertTrue(is_long(story))
        self.assertFalse(is_long(WISH))
        inputs, _context = await build_book_inputs(user_intent=story, language='ja')
        self.assertEqual([(text.name, text.text) for text in inputs.texts], [('貼り付けた文章', story)])
        inputs, _context = await build_book_inputs(user_intent=WISH, language='ja')
        self.assertEqual(inputs.texts, [])


BOOK_CREATOR = 'upstream/DeepTutor/web/app/(workspace)/learning/books/components/BookCreator.tsx'


def shape(words):
    """The keys of *words*, and the places in each text that are filled in later."""
    if isinstance(words, dict):
        return {key: shape(value) for key, value in words.items()}
    if isinstance(words, list):
        return len(words)
    return sorted({name for _, name, _, _ in string.Formatter().parse(str(words)) if name})


if __name__ == '__main__':
    unittest.main()
