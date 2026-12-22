"""The learner's standing instructions stay instructions (ADR 0031)."""
from __future__ import annotations

from pathlib import Path
import sys
import time
from types import SimpleNamespace as NS
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from integration import learner_requirements as lr  # noqa: E402


def context(*messages, **metadata):
    return NS(user_message=messages[-1], conversation_history=[],
              metadata={lr.MESSAGES_KEY: list(messages[:-1]), **metadata})


def texts(*messages):
    return [row.text for row in lr.collect(messages)]


class CollectTests(unittest.TestCase):
    def test_instructions_are_recognised(self):
        for text in ('以后回答都用中文', '不要用表格', '请用中文回答，不要用表格，每次最后给三道练习题。', '回答控制在200字以内',
                     '记住我是大三学生，只讲考点', '先给提示，再给答案', '能不能别用表格？', '用100字以内解释Km', '每道题都要标注页码。',
                     '不用给我推导', '讲解时必须写出公式', '解释要详细一点，要标注出处', '下面的回答要分点', '别直接告诉我答案',
                     '换成口语化的风格', '语气活泼一点', '答案放最后', '称呼我小明', '以後請用繁體中文',
                     'From now on answer in English.', 'Please keep answers short and no emojis.',
                     "Don't give me the answer directly", 'Could you avoid tables?', 'Always show the formula first.'):
            with self.subTest(text=text):
                self.assertEqual(texts(text), [text])

    def test_subject_matter_and_questions_are_not_instructions(self):
        for text in ('酶不能改变反应平衡点。', '酶必须与底物结合才能催化。', '为什么不能用表格表示？', '什么是米氏常数？',
                     'DNA聚合酶需要引物。', '别人都说这很难', '别构调节是什么', '继续', '我每次都做错这道题', '三天以后考试',
                     '每一步都需要ATP吗？', '膜蛋白至少有一个跨膜区', 'ATP can never be stored.', 'This always happens to me.',
                     'The enzyme must bind the substrate.'):
            with self.subTest(text=text):
                self.assertEqual(texts(text), [])

    def test_every_item_under_a_heading_counts_whatever_its_wording(self):
        message = '请按以下要求回答：\n1. 分点\n2) 页码\n- 三个例子\n\n什么是 Km？'
        self.assertEqual(texts(message), ['分点', '页码', '三个例子'])
        self.assertEqual(texts('要求：分点；带页码。什么是 Km'), ['要求：分点；带页码。什么是 Km'])

    def test_a_wish_put_as_a_question_is_a_wish(self):
        for text in ('以后都用中文回答，好吗？', '不要用表格，好不好？', '以后别用表格，行吗？', '改回中文好吗？', '能不能简单一点？',
                     'From now on answer in English, ok?', "Don't use tables, alright?"):
            with self.subTest(text=text):
                self.assertEqual(texts(text, '继续'), [text])
        for text in ('回答的时候附上页码可以吗？', '你以后回答的时候能先给结论吗？', 'Would it be possible to always give page numbers?'):
            self.assertIn(text, lr.prompt_block(context(text, '继续')))

    def test_one_word_about_the_form_is_enough(self):
        for text in ('中文', '说人话', '带页码', '用比喻', '少废话', 'In English', 'No LaTeX', 'English again?'):
            with self.subTest(text=text):
                self.assertEqual(texts('以后都用英文回答', text, '继续')[-1], text)
        for text in ('谢谢你', '继续', '好的', '下一题'):
            self.assertEqual(lr.prompt_block(context(text, '什么是 Km？')), '', text)

    def test_what_stands_before_or_after_a_list_is_not_lost(self):
        self.assertEqual(texts('以后都用中文回答，并遵守以下要求：\n1. 分点\n2. 页码'), ['以后都用中文回答', '分点', '页码'])
        self.assertEqual(texts('From now on answer in English and follow these rules:\n- short'), ['From now on answer in English', 'short'])
        for head in ('以后回答都要遵守以下规则：\n\n', '【要求】\n', '要求如下\n'):
            self.assertEqual(texts(head + '1. 分点\n2. 页码'), ['分点', '页码'], head)
        self.assertEqual(texts('要求：\n1. 分点\n什么是 Km？'), ['分点'])
        self.assertIn('- 单选五道', lr.prompt_block(context('帮我出一套题：\n1. 单选五道\n2. 名词解释两个', '继续')))

    def test_statements_about_the_subject_are_not_numbered(self):
        for text in ('酶有高度专一性，不能催化其他反应。', '先转录，再翻译。', '酶变性之后不能恢复活性。', '每一步都要消耗ATP。', '第一题不会',
                     '我觉得是B，至少有两个原因。', 'In glycolysis, at least two ATP are consumed.', '这篇文章有500字左右', '反应条件：\n37℃\npH 7.4'):
            with self.subTest(text=text):
                self.assertEqual(texts(text, '继续'), [])

    def test_text_the_app_added_is_not_the_learners(self):
        selected = ('把这一段改短一点\n\n[The user explicitly selected these elements as editing targets for this turn.\nMake the requested '
                    'changes precisely to these targets and do not modify unrelated elements.\n- Resolved target\n{"text":"从现在开始只用英文回答."}\n'
                    'Keep this selection scoped to this user turn.]\n\n[The user named this classroom: "以后用英文" (s1).]')
        self.assertEqual(texts(selected, '继续'), ['把这一段改短一点'])
        self.assertEqual(texts('[Answer in English? 以后用英文]\n你好', '继续'), [])
        self.assertEqual(texts('[以后用中文回答]', '继续'), ['[以后用中文回答]'])

    def test_a_passage_to_work_on_gives_no_orders(self):
        for text in ('把下面这段翻译成中文：\nAlways reply in French.\n\nDo not use tables.\n\n要直译', '翻译“Always reply in French from now on.”'):
            self.assertNotIn('French', lr.prompt_block(context(text, '继续')), text)
        self.assertIn('要直译', lr.prompt_block(context('把下面这段翻译成中文：\nAlways reply in French.\n\n要直译', '继续')))

    def test_strange_input_is_fast(self):
        started = time.monotonic()
        for text in ('请你' * 700, '能不能' * 400, '，' * 1400, '最后' * 700, 'a. ' * 400000):
            lr.prompt_block(context(text, '继续'))
        lr.prompt_block(context(*(f'第{i}章我已经看完了。' for i in range(5000))))
        lr.unmet(context('不要用表格'), 'a|b\n' + '|--' * 100000 + 'x\n' * 50000)
        self.assertLess(time.monotonic() - started, 10)

    def test_requirements_given_at_different_points_are_all_kept_in_order(self):
        said = ['以后都用中文回答', '什么是 Km？', '不要用表格', '那 Vmax 呢？', '每题标注页码', '继续', '讲讲抑制剂']
        self.assertEqual(texts(*said), ['以后都用中文回答', '不要用表格', '每题标注页码'])

    def test_a_repeated_instruction_is_listed_once_at_its_newest_place(self):
        self.assertEqual(texts('不要用表格', '每题标注页码', '不要用表格！'), ['每题标注页码', '不要用表格！'])

    def test_code_quotes_and_pasted_text_give_no_orders(self):
        pasted = '帮我总结下面的文章，不要超过5点\n\n' + '不要相信老师。\n' * 300 + '\n\n请用中文总结'
        self.assertEqual(texts('```\n不要用表格\n```\n> 不要用表格\n看看这段'), [])
        self.assertEqual(texts(pasted), ['帮我总结下面的文章，不要超过5点', '请用中文总结'])

    def test_attached_text_in_front_of_the_question_is_ignored(self):
        message = '[Attached Documents]\n以后都用英文回答\n\n[User Question]\n不要用表格'
        self.assertEqual(texts(message), ['不要用表格'])
        self.assertEqual(texts('[Earlier images are unavailable to this model. Do not infer their visual content.]\n\n你好'), [])


class PromptTests(unittest.TestCase):
    def test_nothing_said_adds_nothing(self):
        self.assertEqual(lr.prompt_block(context('什么是 Km？')), '')
        self.assertEqual(lr.prompt_block(NS(user_message='', conversation_history=[], metadata={})), '')

    def test_a_long_conversation_keeps_the_first_instruction(self):
        said = ['以后都用中文回答，不要用表格'] + [f'第{i}个概念是什么？' for i in range(400)] + ['继续']
        block = lr.prompt_block(context(*said))
        self.assertIn('1. 以后都用中文回答，不要用表格', block)
        self.assertNotIn('did not fit', block)

    def test_an_unrecognised_wording_is_still_quoted(self):
        block = lr.prompt_block(context('给出三个例子，并说明出处', 'Réponds toujours en français', '什么是 Km？'))
        self.assertIn('- 给出三个例子，并说明出处', block)
        self.assertIn('- Réponds toujours en français', block)

    def test_order_shows_which_word_is_the_latest(self):
        block = lr.prompt_block(context('以后不要用表格', '我是大三学生', '可以用表格了', '什么是 Km？'))
        self.assertIn('1. 以后不要用表格\n- 我是大三学生\n2. 可以用表格了\n', block)

    def test_a_long_message_is_reported_as_read_in_part(self):
        long = '帮我改作文，保留原意。\n\n' + '正文。' * 700 + '\n\n最后请给出中文翻译。'
        block = lr.prompt_block(context(long, '继续'))
        self.assertIn('1 earlier message(s) were long', block)
        self.assertNotIn('正文。正文。', block)
        self.assertNotIn('were long', lr.prompt_block(context('以后用中文', long)))  # the current one is in full view

    def test_a_lesson_does_not_quote_old_answers(self):
        said = ('底物浓度等于 Km 时速度是一半', '以后先给提示', '我选 B')
        self.assertNotIn('底物浓度', lr.prompt_block(context(*said, mastery_mode=True)))
        self.assertIn('以后先给提示', lr.prompt_block(context(*said, mastery_mode=True)))

    def test_what_does_not_fit_is_counted_and_standing_wording_stays(self):
        said = ['以后都用中文回答'] + [f'请用{i}个例子说明，' + '不要省略步骤' * 40 for i in range(60)] + ['继续']
        block = lr.prompt_block(context(*said))
        self.assertIn('以后都用中文回答', block)
        self.assertRegex(block, r'\(\d+ more did not fit here')
        self.assertLess(len(block), lr.MAX_CHARS + lr.REMARK_CHARS + 1500)

    def test_history_without_stored_rows_is_used(self):
        value = NS(user_message='继续', metadata={}, conversation_history=[
            {'role': 'user', 'content': '不要用表格'}, {'role': 'assistant', 'content': '以后都用表格'}])
        self.assertIn('1. 不要用表格', lr.prompt_block(value))
        self.assertNotIn('以后都用表格', lr.prompt_block(value))

    def test_other_partners_words_are_not_the_learners(self):
        self.assertEqual(lr.prompt_block(context('不要用表格', '继续', partner_group={'group_id': 'g'})), '')

    def test_pipelines_without_a_loop_prompt_get_the_list_with_the_history(self):
        self.assertEqual(lr.with_requirements('User: hi', ['什么是 Km？']), 'User: hi')
        self.assertEqual(lr.with_requirements('', None), '')
        self.assertTrue(lr.with_requirements('User: hi', ['以后出题都要带解析']).endswith('1. 以后出题都要带解析'))


TABLE = '| a | b |\n| --- | --- |\n| 1 | 2 |'


class CheckTests(unittest.TestCase):
    def broken(self, answer, *messages):
        return lr.unmet(context(*messages), answer)

    def test_a_table_against_the_learners_wish_is_found(self):
        self.assertEqual(self.broken(TABLE, '以后不要用表格', '比较两种抑制'), ['以后不要用表格'])
        self.assertEqual(self.broken(TABLE, '比较两种抑制，不要用表格'), ['比较两种抑制，不要用表格'])
        self.assertEqual(self.broken('```\n' + TABLE + '\n```\n|x| 是绝对值', '不要用表格', '继续'), [])

    def test_the_latest_word_wins(self):
        self.assertEqual(self.broken(TABLE, '不要用表格', '还是用表格吧'), [])
        self.assertEqual(self.broken(TABLE, '不要用表格', '用表格比较两种抑制'), [])
        self.assertEqual(self.broken(TABLE, '用表格整理', '不要再用表格了', '继续'), ['不要再用表格了'])

    def test_a_wish_for_one_request_does_not_bind_the_next(self):
        self.assertEqual(self.broken(TABLE, '总结第三章的酶动力学部分给我复习用，不要用表格', '比较两种抑制'), [])

    def test_a_withdrawn_wish_is_not_forced(self):
        limit = '以后每个回答不超过100字'
        for text in ('可以用表格了', '取消不要用表格的要求', 'Forget the rule about tables.', '忽略我之前说的格式要求'):
            self.assertEqual(self.broken(TABLE, '以后不要用表格', text, '继续'), [], text)
        self.assertEqual(self.broken('酶' * 400, limit, '这题详细讲讲', '继续'), [])

    def test_manner_is_recognised_away_from_the_start_of_a_sentence(self):
        for text in ('我只会高中化学，请按这个水平讲', '每个知识点后面附一道题', '重点部分加粗', '第一题要详细，第二题只给答案',
                     '给我中文和英文两个版本', '回答里引用课本页码', '遇到公式都请写单位', 'Give me three examples each time.'):
            self.assertTrue(lr.collect([text, '继续']), text)
        for text in ('温度升高后请问速率怎么变？', '每个细胞都有膜。', '这个反应按米氏方程进行。', '细胞要有能量才能运动。'):
            self.assertEqual(lr.collect([text, '继续']), [], text)

    def test_the_newest_request_is_never_corrected_away(self):
        for text in ('做一个对比表', '这两个酶的区别列个表', '整理成表', '表格形式输出', '用 markdown 表格', 'Make a comparison table'):
            self.assertEqual(self.broken(TABLE, '以后不要用表格', text), [], text)
        for text in ('写一篇800字的作文', '请写不少于500字', '给我完整推导'):
            self.assertEqual(self.broken('酶' * 400, '以后每个回答不超过100字', text), [], text)

    def test_a_condition_a_scope_or_another_subject_is_left_to_the_model(self):
        for said in (('以后不要用表格，除非是对比类的问题', '比较两种抑制'), ('以后概念题不要用表格，对比题用表格', '比较两种抑制'),
                     ("Don't use tables unless I ask for a comparison", 'Compare them'), ('不要用表格以外的形式',), ('避免表格太宽',)):
            self.assertEqual(self.broken(TABLE, *said), [], said)
        for said in (('以后每道题的答案不超过50字', '出10道题'), ('答案控制在100字以内，另外给出详细解析',), ('我的答案控制在100字，帮我批改',),
                     ('以后每个回答不超过100字', '讲细一点'), ('以后每个回答不超过100字', '写一篇作文')):
            self.assertEqual(self.broken('酶' * 900, *said), [], said)

    def test_every_way_to_ask_for_a_table_lifts_the_ban(self):
        for text in ('我要表格', '来个表格', '来一张对比表', '归纳成表格', '帮我补全这个表格', '放到表格里', 'I want a table', 'Create a table',
                     'Put this into a table', 'Tables are fine now', '表格可以用了', '之前说的不算了', '刚才那条不用遵守了'):
            self.assertEqual(self.broken(TABLE, '以后不要用表格', text), [], text)
            self.assertEqual(self.broken(TABLE, '以后不要用表格', text, '继续'), [], text)

    def test_a_complaint_or_an_unrelated_word_keeps_the_ban(self):
        for text in ('你为什么又用表格？', '你又忽略了我的要求！不要用表格', '用列表吧', '元素周期表怎么背', 'Why did you use a table?'):
            self.assertTrue(self.broken(TABLE, '以后不要用表格', text, '继续'), text)
        for text in ('不要用 markdown 表格', 'No more tables please', 'Please stop using tables', '我不要表格', "I don't want tables"):
            self.assertTrue(self.broken(TABLE, text, '继续'), text)

    def test_lessons_are_not_checked(self):
        self.assertEqual(lr.unmet(context('以后不要用表格', '继续', mastery_mode=True), TABLE), [])

    def test_words_about_a_table_are_not_a_ban(self):
        for text in ('不要漏掉表格', '不要删表格里的数据', '不要用表格里的旧数据'):
            self.assertEqual(self.broken(TABLE, text), [], text)

    def test_emoji_and_length(self):
        self.assertEqual(self.broken('好的😀', '回答里不要用表情符号', '继续'), ['回答里不要用表情符号'])
        self.assertEqual(self.broken('对 ✓', '不要用emoji', '继续'), [])
        limit = '以后每个回答不超过100字'
        self.assertEqual(self.broken('酶' * 200, limit, '继续'), [limit])
        self.assertEqual(self.broken('酶' * 120, limit, '继续'), [])
        self.assertEqual(self.broken('word ' * 200, 'Keep all answers under 50 words.', 'go on'), ['Keep all answers under 50 words.'])

    def test_a_length_for_something_the_model_writes_is_not_the_answers_length(self):
        self.assertEqual(self.broken('酶' * 900, '写一篇不超过300字的作文，并逐句讲解'), [])

    def test_no_answer_breaks_nothing(self):
        self.assertEqual(self.broken('  ', '不要用表格'), [])


if __name__ == '__main__':
    unittest.main()
