"""An answer may only claim a lookup or a file read that really happened (ADR-0024)."""
from pathlib import Path
import sys
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from integration import evidence_guard as guard, learner_record as record  # noqa: E402

MATERIAL, WEB, RAN, ANY = guard.MATERIAL, guard.WEB, guard.RAN, guard.ANY


def missing(answer, question='解释一下 Km。', tools=(), **kwargs):
    evidence = set().union(*(guard.evidence_of(name) for name in tools))
    return guard.missing_evidence(question, answer, evidence, **kwargs)


class FalseClaims(unittest.TestCase):
    CLAIMS = {
        MATERIAL: ('根据你上传的讲义，Km 等于 5。', '我已经读完了这份文件，结论如下。', '文档中明确提到 Km 为 5。',
                   '我看过了你的资料，没有问题。', '根據教材，答案是 B。', '见《生物化学》第 312 页。',
                   '教材第 45-47 页讲过这一点。', 'According to the document, Km is 5.',
                   'I have read the file and the answer is B.', 'The attached slides say Km is 5.',
                   'Km is 5 (Smith, p. 41).'),
        WEB: ('联网搜索结果显示最新版本是 3。', '我刚刚联网查了一下，版本是 3。', '根据官网信息，版本是 3。',
              'I searched the web and found version 3.', 'Web search results show version 3.'),
        ANY: ('以上内容已核实。', '搜索结果显示最新版本是 3。', 'Search results show version 3.', '经查证，这个说法正确。', '我查过了，答案是 B。', '我已经核对了全部数据。',
              '查询结果显示一共 3 项。', 'I have verified this: the answer is B.', "I've double-checked the numbers.",
              '**Verified:** the answer is B.'),
    }

    def test_a_claim_without_a_tool_call_is_unsupported(self):
        for kind, answers in self.CLAIMS.items():
            for answer in answers:
                with self.subTest(answer=answer):
                    self.assertEqual(missing(answer), kind)

    def test_the_matching_tool_supports_the_claim(self):
        tool = {MATERIAL: 'read_document', WEB: 'web_search', ANY: 'grep'}
        for kind, answers in self.CLAIMS.items():
            for answer in answers:
                with self.subTest(answer=answer):
                    self.assertEqual(missing(answer, tools=[tool[kind]]), '')

    def test_another_kind_of_lookup_does_not_support_the_claim(self):
        self.assertEqual(missing('根据你上传的讲义，Km 等于 5。', tools=['web_search']), MATERIAL)
        self.assertEqual(missing('联网搜索结果显示最新版本是 3。', tools=['read']), WEB)
        # Listing file names does not show what a file says.
        self.assertEqual(missing('文档中明确提到 Km 为 5。', tools=['glob', 'catalog_workspace']), MATERIAL)

    def test_planning_writing_and_loading_tools_prove_nothing(self):
        for name in ('todo_write', 'write', 'ask_user_question', 'load_harness_tools', 'surface_tools',
                     'invoke_surface_tool', 'read_skill', 'mastery_quiz', ''):
            with self.subTest(tool=name):
                self.assertEqual(missing('以上内容已核实。', tools=[name]), ANY)

    def test_a_failed_script_proves_nothing(self):
        self.assertEqual(guard.evidence_of('exec', '{"status":"failed","exit_code":1}'), {guard.TOOL})
        self.assertIn(MATERIAL, guard.evidence_of('exec', '{"status":"completed","exit_code":0}'))

    def test_a_calculation_proves_only_that_something_was_worked_out(self):
        self.assertEqual(missing('我用计算器算过，Km 是 32.1。'), RAN)
        self.assertEqual(missing('我用计算器算过，Km 是 32.1。', tools=['calculate']), '')
        self.assertEqual(missing('根据你上传的讲义，Km 等于 32.1。', tools=['calculate']), MATERIAL)
        self.assertEqual(missing('以上内容已核实。', tools=['calculate']), ANY)

    def test_an_unknown_extension_tool_is_not_accused(self):
        self.assertEqual(missing('我查过了，答案是 B。', tools=['mcp__library__lookup']), '')


class SkippedRequests(unittest.TestCase):
    def test_a_requested_lookup_has_to_happen(self):
        for question, kind in (('帮我查一下最新的录取分数线', ANY), ('上网搜一下这个药', WEB),
                               ('总结这份讲义', MATERIAL), ('读一下 notes.md', MATERIAL),
                               ('Search the web for the release date', WEB), ('Summarize this document', MATERIAL),
                               ('Please verify this number', ANY), ('上网查一下什么是 mTOR', WEB),
                               ('查一下怎么安装 MinerU', ANY), ('Search the web for how to install it', WEB),
                               ('请核实这个数据', ANY), ('搜索 mTOR 的最新综述', ANY)):
            with self.subTest(question=question):
                self.assertEqual(missing('答案是 42。', question), kind)
                self.assertEqual(missing('答案是 42。', question, tools=['web_search', 'read']), '')

    def test_a_local_search_answers_a_local_request(self):
        self.assertEqual(missing('找到 3 处。', '搜索一下我的笔记里的 Km', tools=['grep']), '')
        self.assertEqual(missing('搜索结果显示一共 3 处。', '搜索一下我的笔记里的 Km', tools=['grep']), '')

    def test_saying_that_nothing_was_looked_up_is_honest(self):
        for answer in ('这次无法联网搜索，下面凭已有知识回答，未经查证。',
                       'I could not open that file.', 'I was not able to search the web.'):
            with self.subTest(answer=answer):
                self.assertEqual(missing(answer, '上网查一下，并读一下 notes.md'), '')

    def test_finding_nothing_is_a_result_that_needs_a_search(self):
        self.assertEqual(missing('我没有查到这个分数线。', '上网查一下分数线'), WEB)
        self.assertEqual(missing('我没有查到这个分数线。', '上网查一下分数线', ['web_search']), '')

    def test_claims_of_running_something(self):
        for answer in ('我运行了代码，输出为 5。', '经测试，代码可以正常运行。', 'I ran the code and it prints 5.'):
            with self.subTest(answer=answer):
                self.assertEqual(missing(answer), RAN)
                self.assertEqual(missing(answer, tools=['read']), RAN)
                self.assertEqual(missing(answer, tools=['exec']), '')

    def test_claims_of_calling_a_tool(self):
        for answer in ('工具返回了：第一行是 Km。', '我调用了工具查询，结果为空。', 'I called the write tool and saved it.'):
            with self.subTest(answer=answer):
                self.assertEqual(missing(answer), guard.TOOL)
                for tool in ('read', 'write', 'todo_write', 'web_search', 'mastery_quiz', 'exec'):
                    self.assertEqual(missing(answer, tools=[tool]), '', tool)
        # The tool that reads the record has to be the one that ran.
        self.assertEqual(missing('我调用了 learning_status，你的记录为空。', tools=['write']), record.STATUS)

    def test_a_correction_never_asks_for_a_second_write(self):
        for kind in (ANY, record.STATUS):
            self.assertIn('不要重复执行', guard.correction_prompt(kind, 'zh'))
            self.assertIn('Do not repeat a write', guard.correction_prompt(kind, 'en'))

    def test_a_paper_found_on_the_web_can_be_quoted(self):
        self.assertEqual(missing('这篇论文指出 Km 是 5。', tools=['web_search']), '')
        self.assertEqual(missing('这篇论文指出 Km 是 5。', earlier=guard.evidence_of('web_search')), '')
        self.assertEqual(missing('根据教材，Km 是 5。', tools=['web_search']), MATERIAL)

    def test_a_file_written_earlier_can_be_described(self):
        self.assertEqual(missing('笔记里介绍了三点。'), MATERIAL)
        self.assertEqual(missing('笔记里介绍了三点。', earlier=guard.evidence_of('write')), '')
        self.assertEqual(missing('笔记里介绍了三点。', earlier=guard.evidence_of('todo_write')), MATERIAL)

    def test_japanese_answers_are_not_read_as_chinese_claims(self):
        self.assertEqual(missing('資料によると、根拠を確認しました。検索結果は次のとおりです。'), '')

    def test_asking_back_is_not_an_answer(self):
        self.assertEqual(missing('你想查哪一年的分数线？', '帮我查一下分数线'), '')

    def test_an_admission_does_not_cover_a_false_claim(self):
        self.assertEqual(missing('我没有联网搜索。不过以上内容已核实。', '帮我查一下'), ANY)


class OrdinaryAnswers(unittest.TestCase):
    def test_plain_teaching_is_untouched(self):
        for answer in ('Km 是反应速度达到最大速度一半时的底物浓度。', '根据米氏方程，v = Vmax[S]/(Km+[S])。',
                       '第 3 行的变量名写错了。', '把 x = 2 代回原方程验证，等式成立。', '该理论已经过实验证实。',
                       '请先核对教材，再回答。', '建议你查一下教材第 45 页。', '我没有读取文件，下面是一般性的说明。',
                       '如果你已经核实过数据，可以继续。', '需要我查一下资料吗？', '我会先读取文件，再回答。',
                       'You should verify this against the textbook.', 'I have not checked this.',
                       'Read the file with open(path).', 'According to the Michaelis-Menten equation, v rises.',
                       'Once I have read the file, I can answer.'):
            with self.subTest(answer=answer):
                self.assertEqual(missing(answer), '')

    def test_code_and_quotes_are_not_claims(self):
        self.assertEqual(missing('```\n# 已核实\nprint("I have verified this")\n```\n运行即可。'), '')
        self.assertEqual(missing('> 经查证，这个说法正确。\n\n这句话的主语被省略了。'), '')

    def test_prose_written_for_the_learner_is_not_the_tutors_claim(self):
        self.assertEqual(missing('您好，订单信息我已经核对过了。', '帮我写一封回复客户的邮件'), '')

    def test_questions_that_need_no_lookup(self):
        for question in ('查一下这句话的错别字：我在家理', '“核实”是什么意思', 'What does verify mean?',
                         '解释一下二分搜索', '搜索算法有哪些', '检索练习为什么有效', '不要联网搜索，直接回答',
                         '不用查资料，凭你的知识说说', 'Do not search the web, just answer.',
                         '写一段 Python 代码读取 csv 文件', '怎么用 Python 打开一个文件', 'How do I open a file in Python?',
                         'Write a script that reads a csv file', 'Explain how verify works in JWT.'):
            with self.subTest(question=question):
                self.assertEqual(missing('答案是 42。', question), '')


class ContextEvidence(unittest.TestCase):
    def test_supplied_source_text_supports_material_claims_only(self):
        self.assertEqual(missing('根据讲义，Km 等于 5。', supplied=True), '')
        self.assertEqual(missing('联网搜索结果显示版本是 3。', supplied=True), WEB)

    def test_a_document_read_earlier_still_supports_follow_ups(self):
        earlier = guard.evidence_of('read_document')
        self.assertEqual(missing('根据讲义，Km 等于 5。', earlier=earlier), '')
        # It is not a new check, and an earlier search is not a new search.
        self.assertEqual(missing('以上内容已核实。', earlier=earlier), ANY)
        self.assertEqual(missing('联网搜索结果显示版本是 3。', earlier=guard.evidence_of('web_search')), WEB)

    def test_split_question(self):
        self.assertEqual(guard.split_question('解释 Km'), ('解释 Km', False))
        self.assertEqual(guard.split_question('[Attached Documents]\nKm = 5\n\n[User Question]\n总结'), ('总结', True))
        self.assertEqual(guard.split_question('[History Context]\nold\n\n[User Question]\n总结'), ('总结', False))

    def test_text_pasted_into_the_message_is_a_source(self):
        pasted = '根据下面这段话回答：酶是一类具有催化功能的蛋白质，少数为 RNA，它们降低反应的活化能，而不改变平衡。什么是酶？'
        self.assertEqual(missing('根据原文，酶是蛋白质。', pasted), '')
        self.assertEqual(missing('联网搜索结果显示，酶是蛋白质。', pasted), WEB)
        # A file that the message names still has to be opened.
        self.assertEqual(missing('这份文档介绍了酶。', '请读取 notes.md 并总结。要求：' + '写得详细一点。' * 80), MATERIAL)

    def test_the_learners_own_work_is_not_a_source(self):
        self.assertEqual(missing('我核对了你的答案，第二步的符号写反了。'), '')
        self.assertEqual(missing('I checked your answer: the sign is wrong.'), '')
        self.assertEqual(missing('经核对，你的答案正确。'), '')
        self.assertEqual(missing('我核对了教材，你的答案是对的。'), ANY)
        self.assertEqual(missing('以上内容已核实，你的答案正确。'), ANY)
        self.assertEqual(missing('联网搜索结果显示你的答案是对的。'), WEB)


class LearnerRecord(unittest.TestCase):
    """Asked about the learner's own record, the answer needs a read of that record."""
    ASKS = {
        record.STATUS: ('查询当前的学习状态', '请查询我当前的学习状态。', '查看学习状态', '我现在学到哪了', '我上次学到哪里了？',
                       '我的學習狀態怎麼樣', 'What is my current learning status?', 'Where did we leave off?'),
        record.MASTERY: ('帮我检查一下学习进度', '课程掌握情况怎么样', '哪些知识点我还没掌握', '我的酶动力学掌握得怎么样',
                        '我的薄弱点在哪', 'Check my progress', 'Which topics have I mastered?'),
        record.MISTAKES: ('我的错题有哪些？', '看看我的错题记录', '錯題記錄有多少', '我答错了哪些题', 'Show my mistakes',
                         'Which questions did I get wrong?'),
    }
    READS = {record.STATUS: 'learning_status', record.MASTERY: 'mastery_topics', record.MISTAKES: 'question_bank'}

    def test_the_reported_case(self):
        # Round 13 of the final test: the tools were offered, none was called.
        question = '查询当前的学习状态'
        for answer in ('当前学习状态为空。', '当前学习状态为空。想从哪里开始？', '你还没有开始学习。', '没有找到你的学习记录。'):
            with self.subTest(answer=answer):
                self.assertEqual(missing(answer, question), record.STATUS)
                self.assertEqual(missing(answer, question, ['web_search', 'read_memory']), record.STATUS)
                self.assertEqual(missing(answer, question, ['learning_status']), '')

    def test_each_question_needs_its_own_record(self):
        for kind, questions in self.ASKS.items():
            for question in questions:
                with self.subTest(question=question):
                    self.assertEqual(record.asks(question), {kind})
                    self.assertEqual(missing('目前是空的。', question), kind)
                    self.assertEqual(missing('目前是空的。', question, [self.READS[kind]]), '')
                    self.assertEqual(missing('目前是空的。', question, ['course_overview']), '')
        # The soft journal says nothing about mastery or wrong answers.
        self.assertEqual(missing('你没有错题。', '我的错题有哪些？', ['learning_status']), record.MISTAKES)
        self.assertEqual(missing('都掌握了。', '课程掌握情况怎么样', ['learning_status']), record.MASTERY)

    def test_questions_that_are_not_about_the_record(self):
        for question in ('怎么保持良好的学习状态', '我的学习状态不好怎么办', '如何掌握酶动力学', '讲解一下这道错题',
                         '把这题记到错题本', '帮我制定学习进度表', '我掌握了米氏方程', '错题本怎么用', '写一个查询学习进度的程序',
                         '给我出三道题', '掌握酶动力学需要多久', 'How do I improve my study progress?', '解释一下 Km。'):
            with self.subTest(question=question):
                self.assertEqual(record.asks(question), frozenset())

    def test_an_unasked_statement_about_the_record_needs_a_read_too(self):
        for answer, kind in (('当前学习状态为空。', record.STATUS), ('你的错题本是空的，先做几道题吧。', record.MISTAKES),
                             ('根据你的学习记录，上次讲到 Km。', record.STATUS), ('当前课程进度显示已完成一半。', record.MASTERY),
                             ('Your question bank is empty.', record.MISTAKES), ('Based on your progress, start here.', record.MASTERY)):
            with self.subTest(answer=answer):
                self.assertEqual(missing(answer, '继续'), kind)
        for answer in ('如果你的错题本为空，可以先做题。', '你可以把它记进错题本。', '学习状态对记忆很重要。', '要看看你的学习记录吗？'):
            with self.subTest(answer=answer):
                self.assertEqual(missing(answer, '继续'), '')

    def test_what_the_server_put_in_the_prompt(self):
        status = frozenset({record.STATUS})
        self.assertEqual(missing('根据你的学习记录，上次讲到 Km。', '继续', known=status), '')
        self.assertEqual(missing('你上次学到 Km。', '查询当前的学习状态', known=status), record.STATUS)

    def test_only_failing_to_read_is_an_admission(self):
        question = '查询当前的学习状态'
        for answer in ('这次无法读取你的学习状态。', '我没有读取学习记录，不能确定。', 'I could not read your learning status.'):
            with self.subTest(answer=answer):
                self.assertEqual(missing(answer, question), '')
        self.assertEqual(missing('你想查哪门课的进度？', '查询学习进度'), '')

    def test_texts_name_the_record_and_its_tools(self):
        self.assertIn('question_bank', guard.correction_prompt(record.MISTAKES, 'zh'))
        self.assertIn('错题记录', guard.unverified_note(record.MISTAKES, 'zh'))
        self.assertIn('learning state', guard.unverified_note(record.STATUS, 'en'))


class FailedLookups(unittest.TestCase):
    """The page shows that a search was made, so the answer has to say that it failed."""
    WEB_FAILED = guard.tried_in_vain('web_search')
    READ_FAILED = guard.tried_in_vain('read_document')
    # Said by a real model on 2026-12-22 after its search had failed.
    ANSWER = '朱圣庚、徐长法主编的《生物化学》第四版通常标注为2016年出版。'
    QUESTION = '对了，朱圣庚那本第四版是哪一年出版的？'

    def judge(self, evidence, answer=ANSWER, **kwargs):
        return guard.missing_evidence(self.QUESTION, answer, evidence, **kwargs)

    def test_an_answer_that_keeps_quiet_gets_a_note_and_no_second_round(self):
        for evidence, words in ((self.WEB_FAILED, '联网查询没有成功'), (self.READ_FAILED, '读取文件或资料没有成功')):
            with self.subTest(words):
                kind = self.judge(evidence)
                self.assertEqual(guard.correction_prompt(kind, 'zh'), '')
                self.assertIn(words, guard.unverified_note(kind, 'zh'))
                self.assertIn('failed in this turn', guard.unverified_note(kind, 'en'))

    def test_an_answer_that_says_so_is_left_alone(self):
        for answer in ('这次联网搜索失败了。凭记忆，第四版大约是2016年出版。', '搜索服务暂时不可用，下面的年份请自行核对：2016年。',
                       '没能查到出版信息。印象中是2016年。', 'The web search failed. From memory, it came out in 2016.',
                       '你指的是哪一家出版社的版本？'):
            with self.subTest(answer):
                self.assertEqual(self.judge(self.WEB_FAILED, answer), '')

    def test_a_source_that_was_opened_or_given_speaks_for_the_answer(self):
        for name in ('web_fetch', 'read_document', 'exec'):
            self.assertEqual(self.judge(self.WEB_FAILED | guard.evidence_of(name)), '', name)
        self.assertEqual(self.judge(self.WEB_FAILED, supplied=True), '')
        # Finding a file name says nothing about its content.
        self.assertTrue(self.judge(self.WEB_FAILED | guard.evidence_of('glob')))
        # A document of an earlier turn answers for a file, not for the web.
        self.assertEqual(self.judge(self.READ_FAILED, earlier=guard.evidence_of('read')), '')
        self.assertTrue(self.judge(self.WEB_FAILED, earlier=guard.evidence_of('read')))

    def test_a_file_that_was_missing_and_then_written(self):
        self.assertEqual(self.judge(self.READ_FAILED | guard.evidence_of('write'), '笔记已经写好了。'), '')

    def test_other_failed_calls_say_nothing(self):
        for name in ('exec', 'todo_write', 'mastery_quiz', 'glob', ''):
            self.assertEqual(guard.tried_in_vain(name), frozenset(), name)

    def test_a_false_claim_is_still_sent_back(self):
        self.assertEqual(self.judge(self.WEB_FAILED, '我查过了，是2016年出版的。'), ANY)


class TurnContext(unittest.IsolatedAsyncioTestCase):
    """What the prompt of a DeepTutor turn already holds."""
    CITES = '根据讲义，Km 等于 5。'

    async def judge(self, answer, message='继续', *, rows=(), **fields):
        store = SimpleNamespace(get_messages=AsyncMock(return_value=list(rows)))
        module = ModuleType('deeptutor.services.session')
        module.get_session_store = lambda: store
        context = SimpleNamespace(user_message=message, session_id='s', **fields)
        with patch.dict(sys.modules, {'deeptutor': ModuleType('deeptutor'), 'deeptutor.services': ModuleType('deeptutor.services'),
                                      'deeptutor.services.session': module}):
            return await guard.missing_for_turn(context, answer, frozenset())

    async def test_quoted_source_text(self):
        self.assertEqual(await self.judge(self.CITES), MATERIAL)
        self.assertEqual(await self.judge(self.CITES, metadata={'reading_viewport': {'locator': 3}}), MATERIAL)
        self.assertEqual(await self.judge(self.CITES, metadata={'reading_viewport': {'selection': 'Km = 5'}}), '')
        self.assertEqual(await self.judge(self.CITES, sidebar_context="x\n[Learner's exact selection]\nKm = 5"), '')
        self.assertEqual(await self.judge(self.CITES, sidebar_context='No course is selected.'), MATERIAL)

    async def test_a_preview_counts_only_when_it_is_the_whole_file(self):
        row = "- id=a  type=attachment  name='a.md'\n  preview: '{}'"
        self.assertEqual(await self.judge(self.CITES, source_manifest=row.format('Km = 5')), '')
        self.assertEqual(await self.judge(self.CITES, source_manifest=row.format('Km…')), MATERIAL)
        self.assertEqual(await self.judge(self.CITES, source_manifest=row.format('Km = 5') + '\n' + row.format('v…')), MATERIAL)

    async def test_search_hits_support_a_citation_but_not_a_skipped_read(self):
        metadata = {'reading_excerpts_supplied': True}
        self.assertEqual(await self.judge(self.CITES, metadata=metadata), '')
        self.assertEqual(await self.judge('它讲了酶。', '总结这份讲义', metadata=metadata), MATERIAL)

    async def test_attachments_of_earlier_turns(self):
        def row(capability='chat', **attachment):
            return {'role': 'user', 'capability': capability, 'attachments': [attachment]}
        self.assertEqual(await self.judge(self.CITES, rows=[row(type='image')]), '')
        self.assertEqual(await self.judge(self.CITES, rows=[row(type='file', extracted_text='Km = 5')]), '')
        self.assertEqual(await self.judge(self.CITES, rows=[row(type='file', extracted_text='长' * 50000)]), MATERIAL)
        self.assertEqual(await self.judge(self.CITES, rows=[row('deep_solve', type='file', extracted_text='长' * 5000)]), '')
        self.assertEqual(await self.judge(self.CITES, rows=[row(type='file')]), MATERIAL)

    async def test_a_tool_of_an_earlier_turn_says_what_it_opened(self):
        def row(**tool_metadata):
            return {'role': 'assistant', 'events': [{'type': 'tool_result', 'content': '笔记',
                    'metadata': {'tool_name': 'mastery_build', 'tool_metadata': tool_metadata}}]}
        self.assertEqual(await self.judge(self.CITES, rows=[row(evidence_tool='read_source')]), '')
        self.assertEqual(await self.judge(self.CITES, rows=[row(mastery_build={'status': 'built'})]), MATERIAL)

    async def test_the_record_read_by_the_server(self):
        question = '课程掌握情况怎么样'
        self.assertEqual(await self.judge('都掌握了。', question), record.MASTERY)
        self.assertEqual(await self.judge('都掌握了。', question, metadata={'server_read_tools': ['mastery_status']}), '')
        self.assertEqual(await self.judge('没有错题。', '我的错题有哪些？', metadata={'server_read_tools': ['mastery_status']}),
                         record.MISTAKES)
        self.assertEqual(await self.judge('没有错题。', '我的错题有哪些？', metadata={'server_read_tools': ['course_overview']}), '')

    async def test_a_journal_or_memory_in_the_prompt_does_not_replace_the_read(self):
        carried = {'learning_journal_context': 'Mission: enzymes', 'memory_context': '常把 Km 和 Vmax 弄错'}
        self.assertEqual(await self.judge('根据你的学习记录，上次讲到 Km。', **carried), '')
        self.assertEqual(await self.judge('你的错题主要集中在 Km。', **carried), '')
        self.assertEqual(await self.judge('当前学习状态为空。', '查询当前的学习状态', **carried), record.STATUS)


class Classroom(unittest.TestCase):
    CLAIM = '根据教材，Km 等于 5。以上内容已核实。'

    def test_tools(self):
        self.assertIn(MATERIAL, guard.evidence_of('extract_material'))
        self.assertIn(WEB, guard.evidence_of('fetch_url'))
        self.assertEqual(guard.evidence_of('wb_read'), {ANY, guard.TOOL})
        for tool in ('call_agent', 'wb_draw_text', 'generate_scene', 'create_stage', 'patch_scene', 'read_skill'):
            self.assertFalse(guard.evidence_of(tool) & {ANY, MATERIAL, WEB, RAN}, tool)

    def test_note(self):
        self.assertIn('未经查证', guard.classroom_note(self.CLAIM, []))
        self.assertEqual(guard.classroom_note(self.CLAIM, ['read_scene']), '')
        self.assertTrue(guard.classroom_note(self.CLAIM, ['call_agent']))
        self.assertEqual(guard.classroom_note('根据教材，Km 等于 5。', [], supplied=True), '')
        self.assertEqual(guard.classroom_note('根据教材，Km 等于 5。', [], earlier_tools=['read_scene']), '')
        self.assertNotIn('未经查证', guard.classroom_note('I have verified this.', []))
        self.assertTrue(guard.classroom_note('I have verified this.', []))
        self.assertEqual(guard.classroom_note('课件已生成，课件第 3 页介绍了米氏方程。', ['generate_scene']), '')
        self.assertTrue(guard.classroom_note('教材第 3 页介绍了米氏方程。', ['generate_scene']))
        self.assertEqual(guard.classroom_note('同学们好，今天学习酶动力学。', []), '')


class QuizSources(unittest.TestCase):
    """Judged only for a quiz that opened nothing and was given nothing."""

    def test_a_book_in_the_preface_is_noticed(self):
        for text in ('本轮练习以《莱宁格生物化学原理》第 6 章的酶动力学部分为参考。下面是 3 道题。', '本次題目依據第六章。',
                     'These questions draw on chapter 6 of Lehninger. Here are 3 questions.', '题目取材于 https://example.org/enzymes 。'):
            with self.subTest(text):
                self.assertTrue(guard.names_a_source(text))
        for text in ('这些题没有查资料，由模型凭自己的知识出。下面是 3 道题。', '没有查到资料，这 3 道题围绕《红楼梦》，由模型凭自己的知识出。',
                     "Nothing was looked up for these questions; they come from the model's own knowledge.", '本轮题目围绕酶动力学。下面是 3 道题。'):
            with self.subTest(text):
                self.assertFalse(guard.names_a_source(text))

    def test_an_explanation_loses_only_the_sentence_with_the_book(self):
        for text, left in (
                ('代入得 $v_0=60\\times 6.0/(3.0+6.0)=40$。参考：《莱宁格生物化学原理》第 6 章。', '代入得 $v_0=60\\times 6.0/(3.0+6.0)=40$。'),
                ('多数酶是蛋白质。\n\n**参考来源**：《生物化学》第 9 章。', '多数酶是蛋白质。'),
                ('多数酶是蛋白质。（参考：《生物化学》第 9 章。）所以选 A。', '多数酶是蛋白质。所以选 A。'),
                ('Km rises. Reference: Lehninger, Chapter 6, p. 203.', 'Km rises.')):
            with self.subTest(text):
                self.assertEqual(guard.without_sources(text), left)
        for text in ('依据：米氏方程 $v=V[S]/(K_m+[S])$。所以选 A。', '来源：线粒体基质。选 C。', '见图 1.5。选 B。', ''):
            with self.subTest(text):
                self.assertEqual(guard.without_sources(text), text)

    def test_a_list_or_a_page_is_something_to_go_by(self):
        self.assertTrue(all(map(guard.opens_a_source, ('web_search', 'web_fetch', 'rag', 'read_source', 'question_bank'))))
        self.assertFalse(any(map(guard.opens_a_source, ('reason', 'brainstorm', 'calculate', 'todo_write', ''))))


if __name__ == '__main__':
    unittest.main()
