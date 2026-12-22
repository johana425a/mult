"""A learner who asks about their record gets a tool that reads it, even when it is empty (ADR 0024).

Offline: no network, provider or real learner data.
"""
import asyncio
from contextlib import ExitStack
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = (ROOT / 'runtime/deeptutor-packages' if (ROOT / 'runtime/deeptutor-packages').exists()
           else ROOT / 'upstream/DeepTutor')
READERS = ('learning_status', 'mastery_topics', 'question_bank')


def setUpModule():
    stack = ExitStack()
    unittest.addModuleCleanup(stack.close)
    home = stack.enter_context(tempfile.TemporaryDirectory(prefix='ds-record-'))
    stack.enter_context(patch.dict(os.environ, {
        **{name: home for name in ('DEEPTUTOR_HOME', 'DEEPTUTOR_WORKSPACE_ROOT', 'DEEPSTEAM_STATE_ROOT',
                                   'HOME', 'USERPROFILE', 'APPDATA', 'LOCALAPPDATA')},
        'DEEPTUTOR_VERSION_CHECK_ENABLED': 'false', 'LITELLM_LOCAL_MODEL_COST_MAP': 'True'}))
    stack.enter_context(patch.object(sys, 'path', [str(PACKAGE), str(ROOT), *sys.path]))
    stack.callback(os.chdir, Path.cwd())
    os.chdir(home)


class ToolsForTheRecord(unittest.TestCase):
    def mounted(self, message, **metadata):
        from deeptutor.agents.loop import pipeline
        from deeptutor.core.context import UnifiedContext
        config = SimpleNamespace(model='m', binding='openai', base_url='', api_key='x', api_version=None,
                                 extra_headers={}, reasoning_effort=None)
        with patch.object(pipeline, 'get_llm_config', return_value=config), \
             patch.object(pipeline, 'user_has_question_bank', return_value=False), \
             patch.object(pipeline.AgenticLoopPipeline, '_mastery_nav_available', return_value=False):
            loop = pipeline.AgenticLoopPipeline(language='zh')
            names = loop._compose_enabled_tools(UnifiedContext(user_message=message, language='zh', metadata=metadata))
        return {name for name in names if name in READERS}

    def test_an_empty_record_can_still_be_read(self):
        self.assertEqual(self.mounted('解释 Km'), {'learning_status'})
        self.assertEqual(self.mounted('查询当前的学习状态'), {'learning_status', 'mastery_topics'})
        self.assertEqual(self.mounted('课程掌握情况怎么样'), {'learning_status', 'mastery_topics'})
        self.assertEqual(self.mounted('我的错题有哪些？'), {'learning_status', 'question_bank'})

    def test_only_the_learners_own_words_count(self):
        self.assertEqual(self.mounted('[Attached Documents]\n查询当前的学习状态\n\n[User Question]\n解释 Km'), {'learning_status'})

    def test_an_empty_journal_points_to_the_other_records(self):
        from deeptutor.agents._shared import tool_composition
        from deeptutor.tools.learning_journal_tools import LearningStatusTool

        def read(topics, bank):
            with patch.object(tool_composition, 'user_has_mastery_topics', return_value=topics), \
                 patch.object(tool_composition, 'user_has_question_bank', return_value=bank):
                return asyncio.run(LearningStatusTool().execute())
        result = read(True, True)
        self.assertTrue(result.success)
        self.assertIn('mastery_topics', result.content)
        self.assertIn('question_bank', result.content)
        self.assertNotIn('whole record', read(False, False).content)

    def test_the_tool_text_tells_the_model_to_call_it(self):
        from deeptutor.tools.learning_journal_tools import LearningStatusTool
        self.assertIn('ALWAYS call', LearningStatusTool().get_definition().description)


class ServerReads(unittest.IsolatedAsyncioTestCase):
    """What a capability read before the first model call is reported to the guard."""

    async def test_course_study(self):
        from deeptutor.capabilities.course_study import capability
        from deeptutor.core.context import UnifiedContext
        from deeptutor.services import courses_state
        context = UnifiedContext(active_capability=capability.COURSE_STUDY_NAME, metadata={capability.COURSE_ID_KEY: 'c1'})
        study = capability.CourseStudyLoopCapability()
        with patch.object(courses_state, 'build_course_state', AsyncMock(side_effect=OSError)):
            self.assertIsNone(await study.pre_loop(context, None))
        self.assertNotIn('server_read_tools', context.metadata)
        with patch.object(courses_state, 'build_course_state', AsyncMock(return_value={'course': {'id': 'c1', 'name': 'Bio'}})):
            self.assertIsNotNone(await study.pre_loop(context, None))
        self.assertEqual(context.metadata['server_read_tools'], ['course_overview'])

    async def test_mastery(self):
        import json
        from deeptutor.capabilities.mastery import loop, tools
        from deeptutor.core.context import UnifiedContext
        from deeptutor.core.tool_protocol import ToolResult
        for success in (False, True):
            context = UnifiedContext(metadata={'mastery_path_id': 'p1', 'mastery_mode': True})
            capability = loop.MasteryLoopCapability()
            result = ToolResult(content=json.dumps({'path_id': 'p1'}), success=success)
            with patch.object(tools.MasteryStatusTool, 'execute', AsyncMock(return_value=result)), \
                 patch.object(loop.MasteryLoopCapability, 'is_active', return_value=True):
                await capability.pre_loop(context, None)
            self.assertEqual(context.metadata.get('server_read_tools'), ['mastery_status'] if success else None)

    async def test_reading_excerpts(self):
        from deeptutor.capabilities.reading import capability
        from deeptutor.core.context import UnifiedContext
        for hits in ([], ['- page 3 (verbatim): Km = 5']):
            context = UnifiedContext(user_message='什么是 Km', metadata={capability.MATERIAL_ID_KEY: 'm1'})
            with patch.object(capability.ReadingCapability, '_locate', return_value=hits):
                await capability.ReadingCapability().pre_loop(context, None)
            self.assertEqual(context.metadata.get('reading_excerpts_supplied'), True if hits else None)


if __name__ == '__main__':
    unittest.main()
