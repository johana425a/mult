"""ADR 0031: long stored conversations still deliver every requirement word for word.

The SQLite store, branch selection and ContextBuilder are real. Only the
summariser is a fixture, and a deliberately bad one: it forgets everything the
learner asked for. No model is called.
"""
import asyncio
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from deeptutor.agents.loop.prompt_blocks import LoopPromptAssembler
from deeptutor.core.context import UnifiedContext
from deeptutor.services.cron.executor import _reminder_prompt
from deeptutor.services.partners.sessions import PartnerSessionStore
from deeptutor.services.session import context_builder
from deeptutor.services.session.context_builder import ContextBuilder
from deeptutor.services.session.sqlite_store import SQLiteSessionStore
from integration import learner_requirements as lr

LONG = '酶促反应的速率受底物浓度、温度和 pH 影响。' * 60
ASKED = {0: '我在准备期末考试。以后每个回答最后都要附一道自测题。', 9: '从现在开始不要用表格。',
         21: '专有名词第一次出现时请标英文。', 33: 'Please always give units.', 47: '公式都要推导，不要跳步。'}
LOSSY = 'The learner studied enzymes.'


class LongConversation(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='learner-requirements-')
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.store = SQLiteSessionStore(self.root / 'chat.db')
        self.builder = ContextBuilder(self.store)
        self.llm = SimpleNamespace(model='fixture', max_tokens=1024, context_window=8000, binding=None)
        # tiktoken would download its vocabulary; an estimate is enough to overflow the window.
        for fixture in (patch.object(ContextBuilder, '_summarize', self.lossy),
                        patch.object(context_builder, 'count_tokens', lambda text: len(text or '') // 2)):
            fixture.start()
            self.addCleanup(fixture.stop)
        self.summaries = 0

    async def lossy(self, **_):
        self.summaries += 1
        return LOSSY, []

    def build(self, leaf=None):
        return asyncio.run(self.builder.build(session_id='s', llm_config=self.llm, language='zh', leaf_message_id=leaf))

    async def fill(self, rounds=60):
        await self.store.create_session(session_id='s')
        self.users = []
        for turn in range(rounds):
            text = ASKED.get(turn, f'第{turn}个问题：Km 是什么？')
            self.users.append(await self.store.add_message('s', 'user', text))
            await self.store.add_message('s', 'assistant', LONG)

    def prompt(self, result, message, **metadata):
        turn = UnifiedContext(session_id='s', user_message=message, conversation_history=result.conversation_history,
                              metadata={lr.MESSAGES_KEY: result.learner_messages, **metadata})
        return lr.prompt_block(turn)

    def test_requirements_the_summary_lost_are_still_quoted(self):
        asyncio.run(self.fill())
        for _ in range(3):  # later turns reuse the stored summary
            result = self.build()
            self.assertGreaterEqual(self.summaries, 1)
            self.assertNotIn('自测题', result.context_text)
            block = self.prompt(result, '什么是 Vmax？')
            places = [block.find(text) for text in (
                '以后每个回答最后都要附一道自测题。', *list(ASKED.values())[1:])]
            self.assertNotIn(-1, places, block)
            self.assertEqual(places, sorted(places), 'oldest first')
        self.assertEqual(lr.unmet(UnifiedContext(session_id='s', user_message='什么是 Vmax？', metadata={
            lr.MESSAGES_KEY: result.learner_messages}), '| a | b |\n|---|---|\n| 1 | 2 |'), ['从现在开始不要用表格。'])

    def test_the_builder_says_how_far_the_summary_reaches(self):
        """The Host needs it to know when a session has received everything (passGap)."""
        asyncio.run(self.fill())
        with patch.object(ContextBuilder, '_summarize', side_effect=RuntimeError('offline')):
            self.assertEqual(self.build().summary_covers, 0, 'dropped rows are not summarised rows')
        for _ in range(2):
            result = self.build()
            kept = sum(row['role'] == 'user' for row in result.conversation_history)
            self.assertGreater(kept, 0)
            self.assertEqual(result.summary_covers, len(result.learner_messages) - kept)

    def test_quiz_and_drawing_text_carries_them_too(self):
        asyncio.run(self.fill())
        result = self.build()
        text = lr.with_requirements(result.context_text, result.learner_messages)
        self.assertTrue(text.startswith(result.context_text))
        for wanted in list(ASKED.values())[1:]:
            self.assertIn(wanted, text)

    def test_an_edited_branch_keeps_only_its_own_requirements(self):
        asyncio.run(self.fill(12))

        async def edit():
            # The learner rewrites message 9: the old wording belongs to the other branch.
            before = await self.store.get_messages('s')
            parent = [row for row in before if row['role'] == 'assistant'][8]['id']
            leaf = await self.store.add_message('s', 'user', '从现在开始都用表格。', parent_message_id=parent)
            return await self.store.add_message('s', 'assistant', '好的。', parent_message_id=leaf)
        result = self.build(asyncio.run(edit()))
        block = self.prompt(result, '继续')
        self.assertIn('从现在开始都用表格。', block)
        self.assertIn('自测题', block)
        self.assertNotIn('不要用表格', block)

    def test_the_loop_prompt_carries_the_list_in_chat_and_lessons(self):
        asyncio.run(self.fill(12))
        result = self.build()
        for metadata in ({}, {'mastery_mode': True}):
            turn = UnifiedContext(session_id='s', user_message='继续', language='zh', metadata={
                lr.MESSAGES_KEY: result.learner_messages, **metadata})
            block = LoopPromptAssembler(prompts={}, language='zh').system_prompt(context=turn, tool_manifest='')
            self.assertIn('从现在开始不要用表格。', block)
            self.assertEqual('我在准备期末考试' in block, not metadata, block)

    def test_a_scheduled_reminder_is_not_the_learners_wording(self):
        prompt = _reminder_prompt(SimpleNamespace(message='复习酶动力学'))
        self.assertEqual(lr.block_for([prompt, '继续']), '')

    def test_partner_history_limits_do_not_hide_a_requirement(self):
        store = PartnerSessionStore(self.root / 'partner')
        store.append('web:1', 'user', '以后都用英文回答我。')
        for turn in range(60):
            store.append('web:1', 'user', f'第{turn}个问题：Km 是什么？')
            store.append('web:1', 'assistant', LONG)
        self.assertNotIn('英文回答', str(store.conversation_history('web:1')))
        self.assertIn('以后都用英文回答我。', lr.block_for([*store.learner_messages('web:1'), '继续']))


if __name__ == '__main__':
    unittest.main()
