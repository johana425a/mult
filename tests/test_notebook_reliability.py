"""Notes: kept without a model, read in full, saved from the chat (ADR 0047)."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'upstream' / 'DeepTutor'))
sys.path.insert(0, str(ROOT))

from deeptutor.agents.notebook import analysis_agent, summarize_agent  # noqa: E402
from deeptutor.agents.notebook.analysis_agent import DIRECT_CHARS, NotebookAnalysisAgent  # noqa: E402
from deeptutor.api.routers import mastery_path, notebook as notebook_router  # noqa: E402
from deeptutor.book.materials import BookMaterials  # noqa: E402
from deeptutor.book.models import BookInputs  # noqa: E402
from deeptutor.learning import topic_materials  # noqa: E402
from deeptutor.learning.models import TopicSource  # noqa: E402
from deeptutor.reading.catalog_store import ReadingCatalogStore  # noqa: E402
from deeptutor.reading.knowledge_capture import (  # noqa: E402
    MAX_ROUTE_CHARS, mastery_source_records, organize_workspace_notes, send_workspace_to_notebook)
from deeptutor.reading.models import Annotation  # noqa: E402
from deeptutor.reading.store import ReadingStore  # noqa: E402
from deeptutor.services.notebook.record_text import plain_summary, records_text  # noqa: E402
from deeptutor.services.notebook.service import NotebookManager  # noqa: E402
from deeptutor.tools import write_note as write_note_module  # noqa: E402
from deeptutor.tools.builtin import ListNotebookTool, WriteNoteTool  # noqa: E402
from deeptutor.tools.list_notebook import RECORD_PAGE_CHARS, list_notebooks_or_records  # noqa: E402
from deeptutor.tools.write_note import write_note  # noqa: E402
from deeptutor.utils.passages import shares  # noqa: E402
from integration import evidence_guard  # noqa: E402

KM = 'Km 等于反应速率达到最大值一半时的底物浓度。'
HISTORY = [
    {'role': 'user', 'content': '什么是 Km？'},
    {'role': 'assistant', 'content': KM},
    {'role': 'user', 'content': '那 Vmax 呢？'},
    {'role': 'assistant', 'content': 'Vmax 是酶被底物饱和时的速率。'},
]


def lines(count: int, word: str = '第') -> str:
    return '\n'.join(f'{word} {number} 行讲的是一个普通的步骤。' for number in range(count))


class WithNotebooks(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.manager = NotebookManager(base_dir=str(self.root / 'notebooks'))

    def records(self, notebook_id: str) -> list[dict]:
        return self.manager.get_notebook(notebook_id)['records']


class SavingFromAPage(WithNotebooks):
    """The record is stored first. The model's summary comes after, or not at all."""

    def setUp(self) -> None:
        super().setUp()
        patch = mock.patch.object(notebook_router, 'notebook_manager', self.manager)
        patch.start()
        self.addCleanup(patch.stop)
        self.notebook = self.manager.create_notebook('生化')['id']

    def request(self, **changes):
        values = {'notebook_ids': [self.notebook], 'record_type': 'chat', 'title': 'Km',
                  'user_query': '什么是 Km？', 'output': f'## User\n什么是 Km？\n\n## Assistant\n{KM}'}
        return notebook_router.AddRecordRequest(**{**values, **changes})

    def agent(self, *replies, error=None, wait=None):
        class Agent:
            def __init__(self, language='en') -> None:
                if error is not None:
                    raise error

            async def stream_summary(self, **_kwargs):
                if wait is not None:
                    await wait.wait()
                for reply in replies:
                    yield reply

        return mock.patch.object(notebook_router, 'NotebookSummarizeAgent', Agent)

    async def events(self, request) -> list[dict]:
        return [json.loads(raw.removeprefix('data: '))
                async for raw in notebook_router._stream_add_record_with_summary(request)]

    def test_without_a_working_model_the_record_is_kept(self) -> None:
        for error in (ValueError('No LLM configured'), ConnectionError('down')):
            with self.subTest(error=error), self.agent(error=error):
                events = asyncio.run(self.events(self.request()))
            self.assertEqual([event['type'] for event in events], ['saved', 'summary_chunk', 'result'])
            self.assertEqual(events[-1]['added_to_notebooks'], [self.notebook])
            self.assertEqual(self.records(self.notebook)[-1]['summary'], KM)

    def test_an_empty_or_thought_only_summary_leaves_the_plain_one(self) -> None:
        for reply in ('', '<think>I should summarise this.</think>'):
            with self.subTest(reply=reply), self.agent(reply):
                events = asyncio.run(self.events(self.request()))
            self.assertEqual(events[-1]['summary'], KM)
            self.assertEqual(self.records(self.notebook)[-1]['summary'], KM)

    def test_the_summary_replaces_the_plain_one(self) -> None:
        with self.agent('Km 的', '定义。'):
            events = asyncio.run(self.events(self.request()))
        self.assertEqual(events[0]['summary'], KM)
        self.assertEqual(events[-1]['summary'], 'Km 的定义。')
        self.assertEqual(events[-1]['record']['summary'], 'Km 的定义。')
        self.assertEqual(self.records(self.notebook)[0]['summary'], 'Km 的定义。')

    def test_a_summary_written_as_markdown_is_shown_without_its_marks(self) -> None:
        with self.agent('## 摘要\n\n', '- **Km** 是半最大速率时的底物浓度。\n- 温度', '会影响它。'):
            events = asyncio.run(self.events(self.request()))
        self.assertEqual(events[-1]['summary'], '摘要 Km 是半最大速率时的底物浓度。 温度会影响它。')

    def test_a_closed_window_stops_neither_the_save_nor_the_summary(self) -> None:
        async def close_after_the_first_event() -> None:
            wait = asyncio.Event()
            with self.agent('Km 的定义。', wait=wait):
                stream = notebook_router._stream_add_record_with_summary(self.request())
                await anext(stream)
                self.assertEqual(self.records(self.notebook)[0]['summary'], KM)
                await stream.aclose()
                wait.set()
                await asyncio.gather(*notebook_router._summary_tasks)

        asyncio.run(close_after_the_first_event())
        self.assertEqual(self.records(self.notebook)[0]['summary'], 'Km 的定义。')

    def test_a_summary_the_learner_wrote_meanwhile_stays(self) -> None:
        async def edit_while_the_model_writes() -> None:
            wait = asyncio.Event()
            with self.agent('来自模型。', wait=wait):
                saved = await notebook_router.add_record(self.request())
                self.assertTrue(saved['success'])
                self.manager.update_record(self.notebook, saved['record']['id'], summary='我自己写的。')
                wait.set()
                await asyncio.gather(*notebook_router._summary_tasks)

        asyncio.run(edit_while_the_model_writes())
        self.assertEqual(self.records(self.notebook)[0]['summary'], '我自己写的。')

    def test_a_save_that_no_notebook_took_is_no_success(self) -> None:
        with self.agent('不该被调用'):
            saved = asyncio.run(notebook_router.add_record(self.request(notebook_ids=['gone'])))
        self.assertFalse(saved['success'])
        self.assertEqual(notebook_router._summary_tasks, set())

    def test_a_note_the_learner_wrote_asks_no_model_and_keeps_its_kind(self) -> None:
        async def write() -> dict:
            with self.agent(error=AssertionError('no model is needed')):
                saved = await notebook_router.add_record(
                    self.request(record_type='note', title='我的话', user_query='', output=f'## 记住\n\n{KM}'))
                self.assertEqual(notebook_router._summary_tasks, set())
            return saved

        self.assertTrue(asyncio.run(write())['success'])
        stored = self.records(self.notebook)[0]
        self.assertEqual((stored['type'], stored['summary']), ('note', f'记住 {KM}'))
        self.assertEqual(self.manager.get_statistics()['records_by_type']['note'], 1)

    def test_the_summary_call_leaves_room_for_a_model_that_thinks(self) -> None:
        seen: dict = {}

        async def stream(**kwargs):
            seen.update(kwargs)
            yield '摘要'

        config = mock.Mock(model='some-model', binding='openai', extra_headers={}, api_version=None)
        with mock.patch.object(summarize_agent, 'get_llm_config', return_value=config), \
                mock.patch.object(summarize_agent, 'llm_stream', stream):
            text = asyncio.run(summarize_agent.NotebookSummarizeAgent('zh').summarize(
                title='Km', record_type='chat', user_query='', output=KM))
        self.assertEqual(text, '摘要')
        self.assertEqual(seen['reasoning_effort'], 'none')
        self.assertGreaterEqual(max(value for value in seen.values() if type(value) is int), 4_000)


class TheStoredFile(WithNotebooks):
    def test_a_notebook_named_twice_gets_the_record_once(self) -> None:
        first, second = (self.manager.create_notebook(name)['id'] for name in ('生化', '细胞'))
        saved = self.manager.add_record([second, first, second, 'gone', first], 'chat', 'Km', '', KM)
        self.assertEqual(saved['added_to_notebooks'], [second, first])
        self.assertEqual([len(self.records(notebook)) for notebook in (first, second)], [1, 1])

    def test_cleaning_an_old_summary_does_not_undo_a_save_in_between(self) -> None:
        notebook_id = self.manager.create_notebook('旧笔记')['id']
        self.manager.add_record([notebook_id], 'chat', '一', '', '正文', summary='x')
        path = self.manager._get_notebook_file(notebook_id)
        raw = json.loads(path.read_text(encoding='utf-8'))
        raw['records'][0]['summary'] = '<think>private</think>摘要'
        path.write_text(json.dumps(raw), encoding='utf-8')

        sanitize = self.manager._sanitize_loaded_notebook
        busy = False

        def another_save_lands_here(notebook):
            nonlocal busy
            changed = sanitize(notebook)
            if not busy:
                busy = True
                saving = threading.Thread(
                    target=self.manager.add_record, args=([notebook_id], 'chat', '二', '', '正文'))
                saving.start()
                saving.join()
            return changed

        with mock.patch.object(self.manager, '_sanitize_loaded_notebook', another_save_lands_here):
            read = self.manager.get_notebook(notebook_id)
        self.assertEqual(read['records'][0]['summary'], '摘要')
        self.assertEqual([row['title'] for row in self.records(notebook_id)], ['一', '二'])
        self.assertNotIn('private', path.read_text(encoding='utf-8'))


class WhatRecordsGiveToAPrompt(unittest.TestCase):
    def record(self, title: str, output: str) -> dict:
        return {'id': title, 'title': title, 'output': output, 'summary': '摘要', 'notebook_name': '生化'}

    def analyze(self, records, *, reply=None, error=None) -> tuple[str, int]:
        calls = 0

        async def stream(**_kwargs):
            nonlocal calls
            calls += 1
            if error is not None:
                raise error
            yield reply or ''

        config = mock.Mock(model='some-model', binding='openai', api_version=None)
        with mock.patch.object(analysis_agent, 'llm_stream', stream), \
                mock.patch.object(analysis_agent, 'get_llm_config', return_value=config):
            text = asyncio.run(NotebookAnalysisAgent('zh').analyze(user_question='什么是 Km？', records=records))
        return text, calls

    def test_notes_that_fit_are_the_context_themselves(self) -> None:
        text, calls = self.analyze([self.record('酶', KM), self.record('糖', '糖酵解有十步。')])
        self.assertEqual(calls, 0)
        self.assertIn(KM, text)
        self.assertIn('糖酵解有十步。', text)

    def test_long_notes_are_condensed_and_a_failure_leaves_the_passages(self) -> None:
        long = [self.record('酶', lines(900) + '\n' + KM + '\n' + lines(900)), self.record('糖', lines(900))]
        self.assertEqual(self.analyze(long, reply='Km 是底物浓度。'), ('Km 是底物浓度。', 1))
        for failure in ({'reply': ''}, {'reply': '<think>hm</think>'}, {'error': TimeoutError('slow')}):
            with self.subTest(failure):
                text, _ = self.analyze(long, **failure)
                self.assertIn(KM, text)
                self.assertIn('## 糖 (生化)', text)
                self.assertLessEqual(len(text), DIRECT_CHARS)

    def test_many_records_keep_the_ones_about_the_question_and_name_the_rest(self) -> None:
        records = [self.record(f'笔记{number}', lines(60)) for number in range(80)]
        records[70]['output'] += '\n' + KM
        text, complete = records_text(records, 'Km 是什么', limit=6_000)
        self.assertFalse(complete)
        self.assertIn(KM, text)
        self.assertIn('more record(s) are not shown here', text)
        self.assertLessEqual(len(text), 6_600)

    def test_short_texts_pass_their_room_on(self) -> None:
        self.assertEqual(shares([10, 500, 500], 410), [10, 200, 200])
        self.assertEqual(shares([10, 20], 100), [10, 20])
        self.assertEqual(shares([], 100), [])

    def test_the_plain_summary_is_the_answer_without_its_marks(self) -> None:
        self.assertEqual(plain_summary(f'## User\n什么是 Km？\n\n## Assistant\n**{KM}**'), KM)
        self.assertEqual(plain_summary('# 标题\n\n- 第一点\n- [链接](http://x)'), '标题 第一点 链接')
        self.assertEqual(plain_summary(''), '')
        self.assertEqual(len(plain_summary('字' * 900)), 200)


class ANotebookTakenOut(WithNotebooks):
    def export(self, language: str = 'zh', **record) -> str:
        notebook = self.manager.create_notebook('生化', '第一行\n第二行')['id']
        self.manager.add_record([notebook], **{'record_type': 'chat', 'title': 'Km', 'user_query': '', 'output': '', **record})
        with mock.patch('deeptutor.services.notebook.export.current_language', return_value=language):
            return self.manager.export_markdown(notebook)

    def test_it_speaks_the_learners_language(self) -> None:
        text = self.export(output=f'## User\n什么是 Km？\n\n## Assistant\n{KM}')
        self.assertIn('*聊天 · ', text)
        self.assertIn(f'### 提问\n什么是 Km？\n\n### 回答\n{KM}', text)
        self.assertNotIn('User', text)
        self.assertIn('### Question\n', self.export('en', output=f'## 提问\n什么是 Km？\n\n## 回答\n{KM}'))
        self.assertIn('*笔记 · ', self.export(record_type='note', output=KM))

    def test_the_headings_of_a_record_stay_below_its_title(self) -> None:
        text = self.export(output='# 推导\n\n## 第一步\n\n```python\n# 注释\n```\n\n#不是标题')
        self.assertIn('## Km\n', text)
        self.assertIn('### 推导\n\n#### 第一步\n\n```python\n# 注释\n```\n\n#不是标题', text)

    def test_quotes_hold_every_line_and_say_nothing_twice(self) -> None:
        text = self.export(output=KM, summary='要点一\n要点二')
        self.assertIn('> 第一行\n> 第二行', text)
        self.assertIn('> 要点一\n> 要点二', text)
        self.assertEqual(self.export(output=KM, summary=plain_summary(KM)).count(KM), 1)

    def test_the_question_of_a_research_report_is_kept(self) -> None:
        text = self.export(record_type='research', user_query='比较两种抑制', output='报告正文')
        self.assertIn('**提问**\n\n比较两种抑制\n\n报告正文', text)
        self.assertIn('*研究 · ', text)


class SavingFromTheChat(WithNotebooks):
    def save(self, **changes):
        values = {'mode': 'append', 'title': 'Km', 'conversation_history': HISTORY, 'language': 'zh',
                  'current_user_message': '把刚才的回答存到笔记', 'notebook_manager': self.manager}
        return write_note(**{**values, **changes})

    def test_the_last_answer_is_saved_and_not_the_request_to_save_it(self) -> None:
        notebook_id = self.manager.create_notebook('生化')['id']
        self.assertTrue(self.save(turns_to_include='1').ok)
        record = self.records(notebook_id)[0]
        self.assertEqual(record['output'], '### 提问\n\n那 Vmax 呢？\n\n---\n\n### 回答\n\nVmax 是酶被底物饱和时的速率。')
        self.assertEqual(record['user_query'], '那 Vmax 呢？')
        self.assertEqual(record['summary'], 'Vmax 是酶被底物饱和时的速率。')

    def test_a_first_question_has_to_come_with_the_text(self) -> None:
        self.manager.create_notebook('生化')
        first = self.save(conversation_history=[{'role': 'user', 'content': '解释 Km 并存到笔记'}])
        self.assertFalse(first.ok)
        self.assertIn('`content`', first.error)
        wrapped = '[Workspace Context]\n很长的上下文\n\n[User Question]\n解释 Km 并存到笔记'
        second = self.save(conversation_history=[], content=KM, current_user_message=wrapped)
        self.assertTrue(second.ok)
        record = self.records(second.notebook_id)[0]
        self.assertEqual((record['output'], record['user_query']), (KM, '解释 Km 并存到笔记'))

    def test_a_learner_without_a_notebook_gets_one_with_the_first_note(self) -> None:
        self.assertFalse(self.save(title=' ').ok)
        self.assertEqual(self.manager.list_notebooks(), [])
        first = self.save()
        self.assertTrue(first.ok and first.created_notebook)
        self.assertEqual(first.notebook_name, '我的笔记')
        self.assertEqual(self.save().notebook_id, first.notebook_id)
        self.assertEqual(len(self.records(first.notebook_id)), 2)

    def test_a_notebook_is_found_by_its_name_or_made_on_request(self) -> None:
        biology = self.manager.create_notebook('生化')['id']
        self.manager.create_notebook('Cell Biology')
        self.assertEqual(self.save(notebook_id='「生化」').notebook_id, biology)
        self.assertEqual(self.save(notebook_id='cell  biology').notebook_name, 'Cell Biology')
        self.assertEqual(self.save(new_notebook='生化').notebook_id, biology)
        made = self.save(new_notebook='遗传')
        self.assertTrue(made.ok and made.created_notebook)
        unclear = self.save()
        self.assertFalse(unclear.ok)
        for name in ('生化', 'Cell Biology', '遗传'):
            self.assertIn(name, unclear.error)
        unknown = self.save(notebook_id='物理')
        self.assertFalse(unknown.ok)
        self.assertIn('new_notebook', unknown.error)
        self.assertEqual(len(self.manager.list_notebooks()), 3)

    def test_an_edit_finds_its_record_and_renews_the_summary(self) -> None:
        self.manager.create_notebook('空')
        saved = self.save(new_notebook='生化')
        edited = write_note(mode='edit', record_id=saved.record_id, content='全新的正文。',
                            notebook_manager=self.manager)
        self.assertTrue(edited.ok, edited.error)
        record = self.records(saved.notebook_id)[0]
        self.assertEqual((record['output'], record['summary']), ('全新的正文。', '全新的正文。'))
        missing = write_note(mode='edit', record_id='nope', title='x', notebook_manager=self.manager)
        self.assertIn('list_notebook', missing.error)

    def test_a_long_conversation_is_saved_from_its_start(self) -> None:
        notebook_id = self.manager.create_notebook('生化')['id']
        store = mock.Mock()
        store.get_messages_for_context = mock.AsyncMock(return_value=[
            {'id': 1, 'role': 'user', 'content': '最早的问题'}, {'id': 2, 'role': 'assistant', 'content': '最早的回答'},
            {'id': 3, 'role': 'user', 'content': '整段存下来'}])
        given = [{'role': 'system', 'content': '前文摘要'}, *HISTORY]
        arguments = {'mode': 'append', 'title': '全部', 'turns_to_include': 'all', 'conversation_history': given,
                     'session_id': 's', 'history_leaf': 7, 'language': 'zh'}
        with mock.patch('deeptutor.services.notebook.get_notebook_manager', return_value=self.manager), \
                mock.patch('deeptutor.services.session.get_session_store', return_value=store):
            self.assertTrue(asyncio.run(WriteNoteTool().execute(**arguments)).success)
            store.get_messages_for_context.assert_awaited_once_with('s', leaf_message_id=7)
            store.get_messages_for_context.side_effect = OSError('locked')
            self.assertTrue(asyncio.run(WriteNoteTool().execute(**arguments)).success)
        stored, fallback = (row['output'] for row in self.records(notebook_id))
        self.assertIn('最早的回答', stored)
        self.assertNotIn('整段存下来', stored)
        self.assertIn(KM, fallback)

    def test_the_tool_is_there_before_the_first_notebook(self) -> None:
        from deeptutor.agents._shared.tool_composition import ToolMountFlags, compose_enabled_tools

        registry = mock.Mock()
        registry.get_enabled.return_value = []
        names = compose_enabled_tools(registry=registry, requested_tools=[], optional_whitelist=[],
                                      mount_flags=ToolMountFlags(can_save_notes=True))
        self.assertIn('write_note', names)
        self.assertNotIn('list_notebook', names)
        required = {item.name for item in WriteNoteTool().get_definition().parameters if item.required}
        self.assertEqual(required, {'mode'})


class ReadingANote(WithNotebooks):
    def test_a_note_can_be_read_to_its_end(self) -> None:
        notebook_id = self.manager.create_notebook('生化')['id']
        body = lines(1_500) + '\n' + KM
        record_id = self.manager.add_record([notebook_id], 'chat', '长笔记', '', body)['record']['id']
        self.assertIn(record_id, list_notebooks_or_records(notebook_id='生化', notebook_manager=self.manager).text)
        first = list_notebooks_or_records(record_id=record_id, notebook_manager=self.manager)
        pages = first.summary['pages']
        self.assertGreater(pages, 1)
        self.assertIn('page=2', first.text)
        self.assertLess(len(first.text), RECORD_PAGE_CHARS + 500)
        last = list_notebooks_or_records(record_id=record_id, page=pages, notebook_manager=self.manager)
        self.assertIn(KM, last.text)
        self.assertNotIn('for the next part', last.text)
        self.assertFalse(list_notebooks_or_records(record_id='nope', notebook_manager=self.manager).ok)

    def test_a_damaged_notebook_is_named_and_hides_no_other(self) -> None:
        good = self.manager.create_notebook('好的')['id']
        record_id = self.manager.add_record([good], 'chat', '一', '', KM)['record']['id']
        (self.manager.base_dir / 'broken.json').write_text('{ broken', encoding='utf-8')
        self.assertIn('`broken` — its file is damaged', list_notebooks_or_records(notebook_manager=self.manager).text)
        self.assertIn(KM, list_notebooks_or_records(record_id=record_id, notebook_manager=self.manager).text)

    def test_only_reading_a_note_shows_what_it_says(self) -> None:
        notebook_id = self.manager.create_notebook('生化')['id']
        record_id = self.manager.add_record([notebook_id], 'chat', '一', '', KM)['record']['id']
        with mock.patch('deeptutor.services.notebook.get_notebook_manager', return_value=self.manager):
            listed = asyncio.run(ListNotebookTool().execute(notebook_id=notebook_id))
            read = asyncio.run(ListNotebookTool().execute(record_id=record_id, page='1'))
        self.assertNotIn('evidence_tool', listed.metadata)
        self.assertNotIn(evidence_guard.MATERIAL, evidence_guard.evidence_of('list_notebook'))
        self.assertIn(evidence_guard.MATERIAL, evidence_guard.evidence_of(read.metadata['evidence_tool']))


class NotesAsMaterial(WithNotebooks):
    def test_a_long_first_note_no_longer_makes_a_notebook_unreadable(self) -> None:
        notebook_id = self.manager.create_notebook('生化')['id']
        for title, text in (('长', lines(4_000)), ('短', KM)):
            self.manager.add_record([notebook_id], 'chat', title, '', text)
        with mock.patch('deeptutor.services.notebook.get_notebook_manager', return_value=self.manager):
            material = topic_materials._load_notebook_material(notebook_id, '生化', 20_000)
        self.assertTrue(material.readable)
        self.assertIn('## 长', material.full_text)
        self.assertIn(KM, material.full_text)
        self.assertLessEqual(len(material.full_text), 20_200)

    def test_three_textbooks_leave_room_for_the_notebook_beside_them(self) -> None:
        notebook_id = self.manager.create_notebook('生化')['id']
        for number in range(80):
            self.manager.add_record([notebook_id], 'chat', f'笔记{number}', '', f'{"酶。" * 1_000}\n结尾{number}。')
        names = ('一.pdf', '二.pdf', '三.pdf')
        sources = [TopicSource(id=name, kind='workspace_file', source_id=name, label=name, position=at)
                   for at, name in enumerate(names)]
        sources.append(TopicSource(id='n', kind='notebook', source_id=notebook_id, label='生化', position=3))
        read = [source.model_copy(update={'excerpt': '糖' * 300_000, 'available': True,
                                          'metadata': {'path': source.source_id}}) for source in sources[:3]]
        with mock.patch('deeptutor.services.notebook.get_notebook_manager', return_value=self.manager), \
                mock.patch.object(topic_materials, '_read_files', lambda *_: read):
            notes = topic_materials.build_topic_materials(sources).materials[-1]
        self.assertTrue(notes.readable)
        for number in range(80):
            self.assertIn(f'结尾{number}。', notes.full_text)

    def test_a_book_gets_the_notes_themselves_and_whole_answers(self) -> None:
        records = [{'id': f'r{n}', 'title': f'笔记{n}', 'summary': '摘要', 'output': f'{lines(120)}\n结尾{n}'}
                   for n in range(40)]
        manager = mock.Mock()
        manager.get_records_by_references.return_value = records
        inputs = BookInputs(user_intent='x', notebook_refs=[{'notebook_id': 'n', 'record_ids': []}],
                            chat_history=[{'role': 'assistant', 'content': f'{lines(120)}\n{KM}', 'created_at': 1}])
        with mock.patch('deeptutor.services.notebook.get_notebook_manager', return_value=manager), \
                mock.patch('deeptutor.services.notebook.notebook_manager', manager):
            chunks = BookMaterials(inputs, language='zh').chunks
        text = '\n'.join(chunk.text for chunk in chunks)
        self.assertIn('结尾39', text)
        self.assertIn(KM, text)
        self.assertNotIn('摘要', text)
        self.assertEqual(len({chunk.chunk_id for chunk in chunks}), len(chunks))

    def test_a_route_from_notes_sees_more_than_their_first_lines(self) -> None:
        seen: list[str] = []

        async def complete(prompt: str, **_kwargs) -> str:
            seen.append(prompt)
            return '{"modules": [{"name": "酶", "knowledge_points": null}]}'

        body = mastery_path.GenerateFromNotebookRequest(notebook_id='n', records=[
            {'id': str(n), 'title': f'笔记{n}', 'output': f'{lines(300)}\n## 第 9 章 竞争性抑制 {n}\n{KM}'}
            for n in range(3)])
        with mock.patch('deeptutor.services.llm.complete', complete), \
                self.assertRaises(mastery_path.HTTPException) as raised:
            asyncio.run(mastery_path.generate_from_notebook('book', body))
        self.assertEqual(raised.exception.status_code, 502)
        for number in range(3):
            self.assertIn(f'竞争性抑制 {number}', seen[0])


class NotesFromReading(WithNotebooks):
    def setUp(self) -> None:
        super().setUp()
        self.reading = ReadingStore(self.root / 'reading')
        self.catalog = ReadingCatalogStore(self.root / 'reading')
        self.materials = []
        for number in range(2):
            manifest = self.reading.ingest_units(
                f'{number}' * 16, filename=f'{number}.md', title=f'课本{number}',
                units=[f'第 {page} 章 内容{page}\n{lines(60)}' for page in range(1, 41)])
            self.catalog.register_manifest(manifest)
            self.materials.append(manifest.material_id)
        self.workspace = self.catalog.create_workspace('生化', self.materials).workspace_id
        self.reading.save_annotation(self.materials[1], Annotation(
            annotation_id='', locator=3, kind='highlight', quote='底物浓度', note='考点'))
        self.stores = {'catalog': self.catalog, 'reading_store': self.reading}

    def test_a_route_reaches_the_last_chapter_of_every_material(self) -> None:
        records = mastery_source_records(self.workspace, **self.stores)
        self.assertEqual([record['id'] for record in records], self.materials)
        for record in records:
            self.assertIn('第 40 章 内容40', record['output'])
            self.assertLessEqual(len(record['output']), 12_000)
        self.assertLessEqual(sum(len(record['output']) for record in records), MAX_ROUTE_CHARS)

    def test_the_notes_speak_the_learners_language_and_keep_the_order(self) -> None:
        notes = organize_workspace_notes(self.workspace, language='zh', **self.stores)
        self.assertEqual(list(notes.material_ids), self.materials)
        self.assertLess(notes.markdown.index('## 课本0'), notes.markdown.index('## 课本1'))
        self.assertIn('> 底物浓度\n\n考点\n\n_出处：课本1，第 3 节_', notes.markdown)
        self.assertNotIn('Immersive', notes.markdown)

    def test_sent_to_a_notebook_they_come_with_a_summary(self) -> None:
        notebook_id = self.manager.create_notebook('生化')['id']
        send_workspace_to_notebook(self.workspace, [notebook_id], notebook_manager=self.manager,
                                   language='zh', **self.stores)
        record = self.records(notebook_id)[0]
        self.assertIn('底物浓度 考点', record['summary'])
        self.assertEqual(record['user_query'], '整理我的沉浸式阅读笔记')


if __name__ == '__main__':
    unittest.main()
