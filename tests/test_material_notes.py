"""The notes that the outline of a course and the chapters of a book are made from (ADR 0099)."""
from __future__ import annotations

import asyncio
import re
import tempfile
from pathlib import Path
import unittest
from unittest import mock

from deeptutor.learning import material_notes
from deeptutor.learning.material_notes import PageIndex, Reply, letter_of, read_materials


def pdf(pages: int, *, name: str = 'book.pdf', chars: int = 900, script: str = '糖') -> str:
    """A text as the document reader gives it: every page has a word of its own."""
    rows = [f'[Workspace document: {name}; sha256={"0" * 64}; whole]']
    for page in range(1, pages + 1):
        rows.append(f'[locator={{"page": {page}}}; extraction=text]')
        body = f'第 {page} 页讲标记{page:04d}。' if script == '糖' else f'Page {page} explains mark{page:04d}. '
        rows.append(body + (f'{script}代谢。' if script == '糖' else 'more words ') * (chars // 11 if script != '糖' else chars // 4))
    return '\n'.join(rows)


class Model:
    """Takes notes on every passage it is given, three to a line, unless told otherwise."""

    def __init__(self):
        self.asked: list[tuple[str, str, str | None]] = []
        self.answers: list = []
        self.gate: asyncio.Event | None = None

    async def __call__(self, system, prompt, max_tokens, effort, heard=lambda _so_far: None):
        self.asked.append((system, prompt, effort))
        answer = self.answers.pop(0) if self.answers else self.notes
        if self.gate is not None:
            heard(self.notes(prompt, share=0.5))
            await self.gate.wait()
        answer = answer(prompt) if callable(answer) else answer
        if isinstance(answer, Exception):
            raise answer
        return answer if isinstance(answer, Reply) else Reply(answer)

    @staticmethod
    def notes(prompt: str, *, step: int = 3, share: float = 1.0) -> str:
        numbers = [int(number) for number in re.findall(r'^\[(\d+)\]', prompt, re.M)]
        words = dict(zip(numbers, re.split(r'^\[\d+\][^\n]*\n', prompt, flags=re.M)[1:]))
        numbers = numbers[: max(1, int(len(numbers) * share))]
        groups = [numbers[at: at + step] for at in range(0, len(numbers), step)]
        return '\n'.join(
            f'[{group[0]}-{group[-1]}] 小节{group[0]}｜' + '、'.join(
                mark for number in group for mark in re.findall(r'标记\d+|mark\d+', words[number]))
            for group in groups)

    @property
    def read(self) -> set[str]:
        return {mark for _, prompt, _ in self.asked for mark in re.findall(r'标记\d+|mark\d+', prompt)}


class NotesCase(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name) / 'material-notes'
        self.model = Model()
        self.window = (200_000, True)
        for patch in (mock.patch.object(material_notes, '_folder', lambda: self.folder),
                      mock.patch.object(material_notes, '_model', lambda: self.window)):
            patch.start()
            self.addCleanup(patch.stop)

    async def reading(self, texts, *, seconds=20, names=None, language='zh', **options):
        reading = await read_materials(
            texts, names or {}, language=language, ask=self.model, **options)
        await reading.wait(seconds)
        return reading

    def read(self, texts, **options):
        return asyncio.run(self.reading(texts, **options))

    def notes(self, texts, **options):
        return self.read(texts, **options).notes()


def pages_of(notes, material='b') -> list[int]:
    return [int(stretch.place[1]) for note in notes.all if note.material == material for stretch in note.stretches]


class WholeMaterials(NotesCase):
    def test_every_page_is_read_and_stands_in_a_note(self):
        notes = self.notes({'b': pdf(300)})
        marks = {f'标记{page:04d}' for page in range(1, 301)}
        self.assertEqual(self.model.read, marks)
        self.assertEqual(pages_of(notes), list(range(1, 301)))
        lines = notes.lines()['b']
        self.assertEqual({mark for line in lines for mark in re.findall(r'标记\d+', line)}, marks)
        self.assertTrue(lines[0].startswith('[A1-3] 小节1｜标记0001'), lines[0])
        self.assertEqual(notes.unread('b'), '')
        # Every request is small enough for its notes to be good, and says what it holds.
        self.assertGreater(len(self.model.asked), 5)
        for system, prompt, effort in self.model.asked:
            self.assertLess(len(prompt), 33_000)
            first, last = re.findall(r'^\[(\d+)\]', prompt, re.M)[::len(re.findall(r'^\[(\d+)\]', prompt, re.M)) - 1]
            self.assertIn(f'从 [{first}] 到 [{last}]', system)
            self.assertIn('也就是页码', system)
            self.assertEqual(effort, 'low')

    def test_a_book_is_read_once_for_every_goal_and_book(self):
        self.notes({'b': pdf(120)})
        asked = len(self.model.asked)
        first = self.notes({'b': pdf(120)})
        self.assertEqual(len(self.model.asked), asked)
        # Another goal has it beside other files, in another place and by another name.
        other = self.notes({'a': pdf(40, name='x.pdf', chars=1_000), 'c': pdf(120)})
        marks = [prompt for _, prompt, _ in self.model.asked[asked:]]
        self.assertTrue(all('标记0041' not in prompt for prompt in marks))
        self.assertEqual([note.title for note in first.all], [n.title for n in other.all if n.material == 'c'])
        # In the other language they are other notes.
        self.notes({'b': pdf(120)}, language='en')
        self.assertIn('Write in English', self.model.asked[-1][0])

    def test_a_reply_that_stops_short_is_continued_from_there(self):
        self.model.answers = [lambda prompt: self.model.notes(prompt, share=0.5)]
        notes = self.notes({'b': pdf(30, chars=950)})
        self.assertEqual(len(self.model.asked), 2)
        self.assertIn('从 [16] 到 [30]', self.model.asked[1][0])
        self.assertNotIn('标记0015', self.model.asked[1][1])
        self.assertEqual(pages_of(notes), list(range(1, 31)))
        self.assertEqual(notes.unread('b'), '')

    def test_the_last_line_of_a_cut_reply_is_asked_for_again(self):
        self.model.answers = [
            lambda prompt: Reply('\n'.join(
                f'[{first}-{first + 3}] 第{first}节｜甲。' for first in range(1, 29, 4)) + '\n[29-30] 结', whole=False)]
        notes = self.notes({'b': pdf(30, chars=950)})
        self.assertIn('从 [29] 到 [30]', self.model.asked[1][0])
        self.assertNotIn('结', [note.title for note in notes.all])
        self.assertEqual(pages_of(notes), list(range(1, 31)))

    def test_one_line_about_everything_is_no_note(self):
        self.model.answers = ['[1-30] 全书｜介绍了糖代谢。'] * 3
        notes = self.notes({'b': pdf(30, chars=950)})
        self.assertEqual([effort for _, _, effort in self.model.asked], ['low', 'low', None])
        self.assertEqual(pages_of(notes), list(range(1, 31)))
        self.assertEqual(notes.unread('b'), '第 1–30 页')
        self.assertIn('标记0017', ' '.join(notes.lines()['b']))
        # Next time the model gets another chance.
        self.notes({'b': pdf(30, chars=950)})
        self.assertEqual(len(self.model.asked), 4)

    def test_pages_that_no_line_names_stand_there_with_their_headings(self):
        self.model.answers = ['[1-5] 甲｜一\n[6-9] 乙｜二\n[16-19] 丙｜三\n[20-24] 丁｜四\n[25-30] 戊｜五']
        notes = self.notes({'b': pdf(30, chars=950)})
        self.assertEqual(pages_of(notes), list(range(1, 31)))
        self.assertEqual(notes.unread('b'), '第 10–15 页')

    def test_a_part_that_fails_does_not_take_the_others_with_it(self):
        self.model.answers = [RuntimeError('429')]
        with self.assertLogs(material_notes.logger, 'WARNING'):
            notes = self.notes({'b': pdf(100)})
        self.assertEqual(pages_of(notes), list(range(1, 101)))
        self.assertRegex(notes.unread('b'), r'^第 1–\d\d 页$')

    def test_a_request_that_breaks_off_later_keeps_what_was_noted(self):
        self.model.answers = [lambda prompt: self.model.notes(prompt, share=0.5), RuntimeError('gone')]
        with self.assertLogs(material_notes.logger, 'WARNING'):
            notes = self.notes({'b': pdf(30, chars=950)})
        self.assertEqual(notes.unread('b'), '第 16–30 页')
        self.assertEqual(list(self.folder.glob('*.json')) if self.folder.exists() else [], [])

    def test_a_model_on_this_computer_is_not_asked(self):
        self.window = (200_000, False)
        reading = self.read({'b': pdf(300)})
        self.assertEqual(self.model.asked, [])
        self.assertTrue(reading.complete)
        self.assertEqual(reading.notes().unread('b'), '第 1–300 页')
        self.assertEqual(pages_of(reading.notes()), list(range(1, 301)))

    def test_a_very_long_book_is_read_with_every_page_cut_short(self):
        with mock.patch.object(material_notes, '_MOST_TOKENS', 60_000):
            notes = self.notes({'b': pdf(300)})
        self.assertEqual(self.model.read, {f'标记{page:04d}' for page in range(1, 301)})
        self.assertLess(sum(len(prompt) for _, prompt, _ in self.model.asked), 70_000)
        self.assertEqual(pages_of(notes), list(range(1, 301)))

    def test_a_small_window_gets_small_parts(self):
        self.window = (16_000, True)
        self.notes({'b': pdf(60)})
        self.assertLess(max(len(prompt) for _, prompt, _ in self.model.asked), 9_000)


class OtherMaterials(NotesCase):
    def test_short_materials_come_whole_and_cost_nothing(self):
        notes = self.notes({'b': pdf(4), 'n': '# 错题\n\n竞争性抑制剂使 Km 变大。'})
        self.assertEqual(self.model.asked, [])
        lines = notes.lines()
        self.assertTrue(lines['n'][0].startswith('[B]\n'), lines['n'])
        self.assertIn('竞争性抑制剂使 Km 变大。', lines['n'][0])
        self.assertIn('标记0004', lines['b'][0])

    def test_a_short_note_beside_a_book_is_whole(self):
        notes = self.notes({'b': pdf(200), 'n': '竞争性抑制剂使 Km 变大。'})
        self.assertEqual(notes.lines()['n'], ['[B]\n竞争性抑制剂使 Km 变大。'])
        self.assertTrue(all('竞争性抑制剂' not in prompt for _, prompt, _ in self.model.asked))

    def test_several_middling_files_share_a_request_and_keep_their_names(self):
        texts = {f'f{at}': pdf(9, name=f'讲义{at}.pdf', chars=990) for at in range(4)}
        notes = self.notes(texts, names={key: f'讲义{key[1]}.pdf' for key in texts})
        self.assertLessEqual(len(self.model.asked), 2)
        self.assertIn('# 《讲义', self.model.asked[0][1])
        self.assertNotIn('也就是页码', self.model.asked[0][0])
        for key in texts:
            self.assertEqual(pages_of(notes, key), list(range(1, 10)))

    def test_a_text_without_pages_is_called_by_its_headings_and_lines(self):
        text = '\n\n'.join(f'# 第{at}节 标记{at:04d}\n\n' + '这里是正文。' * 150 for at in range(1, 41))
        notes = self.notes({'w': text})
        self.assertEqual(self.model.read, {f'标记{at:04d}' for at in range(1, 41)})
        self.assertIn('第1节 标记0001', notes.lines()['w'][0])

    def test_english_pages_and_notes(self):
        notes = self.notes({'b': pdf(120, script='s', chars=2_500)}, language='en')
        self.assertEqual(self.model.read, {f'mark{page:04d}' for page in range(1, 121)})
        self.assertRegex(notes.lines()['b'][0], r'^\[A1-3\] 小节1 \| mark0001')

    def test_a_file_that_is_still_recognized_is_read_in_full_parts(self):
        reading = self.read({'b': pdf(70)}, growing={'b'})
        asked = len(self.model.asked)
        self.assertTrue(reading.complete)
        self.assertRegex(reading.notes().unread('b'), r'^第 \d\d–70 页$')
        # Twenty more pages have come: what was read before is not read again.
        self.read({'b': pdf(90)}, growing={'b'})
        self.assertEqual(len(self.model.asked), asked)
        notes = self.notes({'b': pdf(90)})
        self.assertEqual(notes.unread('b'), '')
        self.assertEqual(sum('标记0001' in prompt for _, prompt, _ in self.model.asked), 1)


    def test_a_page_that_was_recognized_later_is_not_covered_by_the_old_notes(self):
        """Issue 64: the file is the same, byte for byte. Its last page had no text before."""
        first = pdf(120).replace('标记0120', '')
        self.notes({'b': first})
        self.assertNotIn('标记0120', self.model.read)
        asked = len(self.model.asked)
        notes = self.notes({'b': pdf(120)})
        self.assertIn('标记0120', ''.join(notes.lines()['b']))
        # Only the part with this page is read once more, and either text keeps its own notes.
        self.assertEqual(len(self.model.asked), asked + 1)
        self.assertNotIn('标记0120', ''.join(self.notes({'b': first}).lines()['b']))
        self.assertEqual(len(self.model.asked), asked + 1)


class WhatAPlanGets(NotesCase):
    def test_the_lines_fit_and_the_ones_about_the_goal_stay_long(self):
        self.model.notes = lambda prompt, **_: '\n'.join(
            f'[{number}] 小节{number}｜' + ('竞争性抑制的动力学。' if int(number) == 250 else '别的内容。') * 40
            for number in re.findall(r'^\[(\d+)\]', prompt, re.M))
        notes = self.notes({'b': pdf(300)})
        lines = notes.lines(about='学会竞争性抑制')['b']
        self.assertEqual(len(lines), 300)
        self.assertLess(sum(map(len, lines)), material_notes.ROOM_TOKENS * 1.3)
        self.assertIn('动力学', lines[249])
        self.assertIn('[A300] 小节300', lines[299])
        self.assertGreater(sum('别的内容' not in line for line in lines), 100)

    def test_a_plan_names_pages_the_way_the_notes_do(self):
        index = PageIndex({
            'b': pdf(60), 'gone': '', 'n': '# 错题\n\n竞争性抑制剂使 Km 变大。\n\n# 笔记\n\n别构酶。'})

        def named(*said):
            return [(run.material, run.stretches[0].number, run.stretches[-1].number, run.label(chinese=True))
                    for run in index.find(said)]

        for said in ('A12-14', 'a12-14', '[A12-14]', 'A12–A14', 'A 12 至 14', 'A14-12', '《生化》A12-14 页'):
            self.assertEqual(named(said), [('b', 12, 14, '第 12–14 页')], said)
        # Runs that touch are one, wherever they stand in the list; others stay apart.
        self.assertEqual(named('A20', 'C2', 'A12-14', 'A15-18'), [
            ('b', 12, 18, '第 12–18 页'), ('b', 20, 20, '第 20 页'), ('n', 2, 2, '笔记')])
        self.assertEqual(named('A'), [('b', 1, 60, '第 1–60 页')])
        for said in ('', 'B', 'A99', 'D1', 'ATP 12', '12-14', 'vitamin'):
            self.assertEqual(named(said), [], said)

    def test_with_one_material_a_number_is_enough(self):
        index = PageIndex({'b': pdf(30)})

        def named(*said):
            return [pages.label(chinese=True) for pages in index.find(said)]

        self.assertEqual(named('12-14'), ['第 12–14 页'])
        self.assertEqual(named('第 5 页', 'p. 7', 'pp9–10'), ['第 5 页', '第 7 页', '第 9–10 页'])
        self.assertEqual(named('B12', '维生素 B6'), [])
        self.assertEqual(PageIndex({'b': pdf(30), 'c': pdf(30)}).find(['12-14']), [])

    def test_a_place_is_found_again_until_the_text_changes(self):
        index = PageIndex({'b': pdf(30), 'n': '# 笔记\n\n一段没有页码的话。'})
        for name in ('A12-14', 'B1'):
            (pages,) = index.find([name])
            found = index.between(pages.material, *pages.ends)
            self.assertEqual(found, list(pages.stretches), name)
        self.assertEqual(index.between('b', ('page', '12'), ('page', '99')), [])
        self.assertEqual(index.between('c', ('page', '12'), ('page', '14')), [])

    def test_what_a_plan_has_left_out(self):
        index = PageIndex({'b': pdf(40), 'c': pdf(3), 'd': pdf(5)})
        taken = {stretch for pages in index.find(['A3-10', 'A12-30', 'B2']) for stretch in pages.stretches}
        # Two pages before the first chapter and one between two topics are no gap.
        self.assertEqual(index.without(taken), ['A31-40', 'C'])

    def test_a_page_without_text_does_not_shift_the_others(self):
        text = '\n'.join(row for row in pdf(60).split('[locator=') if '"page": 13}' not in row
                         ).replace('{"page"', '[locator={"page"')
        lines = self.notes({'b': text})
        self.assertEqual(pages_of(lines), [page for page in range(1, 61) if page != 13])
        self.assertTrue(any(line.startswith('[A10-12] ') for line in lines.lines()['b']))
        (run,) = PageIndex({'b': text}).find(['A12-14'])
        self.assertEqual([stretch.number for stretch in run.stretches], [12, 14])
        self.assertEqual(run.label(chinese=False), 'pages 12–14')

    def test_the_letters_go_on_after_z(self):
        self.assertEqual([letter_of(at) for at in (0, 25, 26, 27, 52)], ['A', 'Z', 'AA', 'AB', 'BA'])
        texts = {f'f{at}': pdf(9, name=f'{at}.pdf') for at in range(30)}
        (run,) = PageIndex(texts).find(['AB3'])
        self.assertEqual((run.material, run.stretches[0].number), ('f27', 3))

    def test_lines_as_models_write_them(self):
        part = material_notes._parts(material_notes._stretches({'b': pdf(20)}, {}), 40_000)[0]
        reply = ('好的，笔记如下：\n\n```\n[1-2] 绪论｜甲\n**[3-5] 抑制**｜乙\n- [6,7] 激活：丙\n【8–9】别构|丁\n'
                 '[10]-[12] 米氏方程｜戊\n  接着上一行\n[13、14] 只有标题\n[99] 不存在｜己\n[20-15] 倒着写｜庚\n```')
        rows = material_notes._rows_in(reply, part, 1)
        self.assertEqual([(row.first, row.last, row.title, row.text) for row in rows], [
            (1, 2, '绪论', '甲'), (3, 5, '抑制', '乙'), (6, 7, '激活', '丙'), (8, 9, '别构', '丁'),
            (10, 12, '米氏方程', '戊 接着上一行'), (13, 14, '只有标题', ''), (15, 20, '倒着写', '庚')])


class WaitingForThem(NotesCase):
    def test_a_turn_waits_as_long_as_it_wants_and_the_reading_goes_on(self):
        told = []

        async def tell(*pages):
            told.append(pages)

        async def turn():
            self.model.gate = asyncio.Event()
            reading = await read_materials({'b': pdf(300)}, {}, language='zh', ask=self.model)
            self.assertFalse(await reading.wait(0.05, tell))
            early = reading.notes()
            self.assertEqual(early.unread('b'), '第 1–300 页')
            self.model.gate.set()
            again = await read_materials({'b': pdf(300)}, {}, language='zh', ask=self.model)
            self.assertTrue(await again.wait(20, tell))
            return again.notes()

        notes = asyncio.run(turn())
        self.assertEqual(notes.unread('b'), '')
        self.assertEqual(sum('标记0001' in prompt for _, prompt, _ in self.model.asked), 1)
        self.assertEqual(told[0], (0, 300))
        self.assertEqual(told[1], (None, None))
        self.assertEqual(told[-1], (None, None))
        self.assertTrue(all(count == 300 for _, count in told if count is not None))

    def test_the_number_of_pages_grows_while_the_notes_are_written(self):
        """Four parts at once end at the same time, and until then it stood at 0 of 300."""
        told = []

        async def tell(*pages):
            told.append(pages)
            if pages[0]:
                self.model.gate.set()

        async def turn():
            self.model.gate = asyncio.Event()
            reading = await read_materials({'b': pdf(100)}, {}, language='zh', ask=self.model)
            with mock.patch.object(material_notes, '_TELL_SECONDS', 0.02):
                self.assertTrue(await reading.wait(20, tell))

        asyncio.run(turn())
        self.assertEqual(told[0], (0, 100))
        read, count = told[1]
        self.assertTrue(20 < read < 80 and count == 100, told)

    def test_the_thoughts_of_a_model_are_not_its_notes(self):
        async def stream(**_request):
            for chunk in ('<think>[1-90]', ' 先看\n[91] 全部\n</think>', '[1-3] 绪论｜', '甲\n[4-', '6] 酶｜乙'):
                yield chunk

        heard = []
        with mock.patch('deeptutor.services.llm.stream', stream):
            reply = asyncio.run(material_notes._ask_the_model('', '', 100, None, heard.append))
        self.assertEqual(heard, ['', '[1-3] 绪论｜甲\n[4-'])
        self.assertEqual(reply.text, '[1-3] 绪论｜甲\n[4-6] 酶｜乙')

    def test_a_part_that_ends_while_another_plan_looks_for_it_is_read_once(self):
        """A learner confirms a proposal while the reading behind it comes to its end."""
        async def two_plans():
            self.model.gate, loop = asyncio.Event(), asyncio.get_running_loop()
            first = await read_materials({'b': pdf(40)}, {}, language='zh', ask=self.model)
            while not self.model.asked:
                await asyncio.sleep(0.001)
            look = material_notes._kept

            async def it_ends():
                self.model.gate.set()
                await first.wait(20)

            def look_too_early(key):
                found = look(key)
                asyncio.run_coroutine_threadsafe(it_ends(), loop).result(20)
                return found

            with mock.patch.object(material_notes, '_kept', look_too_early):
                second = await read_materials({'b': pdf(40)}, {}, language='zh', ask=self.model)
            await it_ends()
            self.assertTrue(await second.wait(20))
            return first.notes(), second.notes()

        first, second = asyncio.run(two_plans())
        prompts = [prompt for _, prompt, _ in self.model.asked]
        self.assertEqual(len(prompts), len(set(prompts)))
        self.assertEqual([note.text for note in first.all], [note.text for note in second.all])

    def test_who_stops_the_turn_stops_what_has_not_begun(self):
        async def turn():
            self.model.gate = asyncio.Event()
            reading = await read_materials({'b': pdf(300)}, {}, language='zh', ask=self.model)
            waiting = asyncio.create_task(reading.wait(20))
            while len(self.model.asked) < material_notes._AT_ONCE:
                await asyncio.sleep(0.001)
            waiting.cancel()
            await asyncio.gather(waiting, return_exceptions=True)
            self.model.gate.set()
            while material_notes._running:
                await asyncio.sleep(0.001)

        asyncio.run(turn())
        self.assertEqual(len(self.model.asked), material_notes._AT_ONCE)
        self.assertEqual(len(list(self.folder.glob('*.json'))), material_notes._AT_ONCE)

    def test_somebody_else_who_waits_for_the_same_pages_still_gets_them(self):
        async def turns():
            self.model.gate = asyncio.Event()
            one = await read_materials({'b': pdf(300)}, {}, language='zh', ask=self.model)
            two = await read_materials({'b': pdf(300)}, {}, language='zh', ask=self.model)
            stopped = asyncio.create_task(one.wait(20))
            waits = asyncio.create_task(two.wait(20))
            await asyncio.sleep(0.05)
            stopped.cancel()
            await asyncio.sleep(0.05)
            self.model.gate.set()
            self.assertTrue(await waits)
            return two.notes()

        self.assertEqual(asyncio.run(turns()).unread('b'), '')
        self.assertEqual(self.model.read, {f'标记{page:04d}' for page in range(1, 301)})


if __name__ == '__main__':
    unittest.main()
