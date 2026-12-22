"""An answer may only claim a lookup or a file read that really happened (ADR-0024)."""
import importlib.util
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('evidence_guard', ROOT / 'integration' / 'evidence_guard.py')
guard = importlib.util.module_from_spec(spec)
spec.loader.exec_module(guard)
MATERIAL, WEB, ANY = guard.MATERIAL, guard.WEB, guard.ANY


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
                     'invoke_surface_tool', 'read_skill', 'mastery_status', ''):
            with self.subTest(tool=name):
                self.assertEqual(missing('以上内容已核实。', tools=[name]), ANY)

    def test_a_failed_script_proves_nothing(self):
        self.assertEqual(guard.evidence_of('exec', '{"status":"failed","exit_code":1}'), frozenset())
        self.assertIn(MATERIAL, guard.evidence_of('exec', '{"status":"completed","exit_code":0}'))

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
        for answer in ('我没有查到这个分数线。', '这次无法联网搜索，下面凭已有知识回答，未经查证。',
                       'I could not open that file.', 'I was not able to search the web.'):
            with self.subTest(answer=answer):
                self.assertEqual(missing(answer, '上网查一下，并读一下 notes.md'), '')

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
        self.assertTrue(guard.split_question('长' * 500)[1])


    def test_the_learners_own_work_is_not_a_source(self):
        self.assertEqual(missing('我核对了你的答案，第二步的符号写反了。'), '')
        self.assertEqual(missing('I checked your answer: the sign is wrong.'), '')
        self.assertEqual(missing('经核对，你的答案正确。'), '')
        self.assertEqual(missing('我核对了教材，你的答案是对的。'), ANY)
        self.assertEqual(missing('以上内容已核实，你的答案正确。'), ANY)
        self.assertEqual(missing('联网搜索结果显示你的答案是对的。'), WEB)


class Classroom(unittest.TestCase):
    CLAIM = '根据教材，Km 等于 5。以上内容已核实。'

    def test_tools(self):
        self.assertIn(MATERIAL, guard.evidence_of('extract_material'))
        self.assertIn(WEB, guard.evidence_of('fetch_url'))
        self.assertEqual(guard.evidence_of('wb_read'), {ANY})
        for tool in ('call_agent', 'wb_draw_text', 'generate_scene', 'create_stage', 'patch_scene', 'read_skill'):
            self.assertEqual(guard.evidence_of(tool), frozenset(), tool)

    def test_note(self):
        self.assertIn('未经查证', guard.classroom_note(self.CLAIM, []))
        self.assertEqual(guard.classroom_note(self.CLAIM, ['read_scene']), '')
        self.assertTrue(guard.classroom_note(self.CLAIM, ['call_agent']))
        self.assertEqual(guard.classroom_note('根据教材，Km 等于 5。', [], supplied=True), '')
        self.assertEqual(guard.classroom_note('根据教材，Km 等于 5。', [], earlier_tools=['read_scene']), '')
        self.assertNotIn('未经查证', guard.classroom_note('I have verified this.', []))
        self.assertTrue(guard.classroom_note('I have verified this.', []))
        self.assertEqual(guard.classroom_note('同学们好，今天学习酶动力学。', []), '')


if __name__ == '__main__':
    unittest.main()
