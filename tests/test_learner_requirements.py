"""The learner's standing instructions stay instructions (ADR 0031)."""
from __future__ import annotations

from pathlib import Path
import re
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


def lines(*messages):
    return re.findall(r'^(?:\d+\.|-) .*$', lr.with_requirements('', messages[:-1]).split('still apply', 1)[-1], re.MULTILINE)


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
        self.assertEqual(texts(message), ['请按以下要求回答：', '分点', '页码', '三个例子'])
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
        for head in ('以后都用中文回答，并遵守以下要求：', 'From now on answer in English and follow these rules:', '以后每次讲解都这样：',
                     '看完我的答案以后：', 'When you explain something, please:', 'Please answer in Chinese using the following format:'):
            self.assertEqual(texts(head + '\n1. 分点\n2. 页码'), [head, '分点', '页码'])
        self.assertEqual(texts('以后回答都要遵守以下规则：\n\n1. 分点')[1:], ['分点'])
        for head in ('【要求】\n', '要求如下\n', '要求：\n\n'):
            self.assertEqual(texts(head + '1. 分点\n2. 页码'), ['分点', '页码'], head)
        self.assertEqual(texts('要求：\n1. 分点\n什么是 Km？'), ['分点'])
        self.assertIn('- 单选五道', lr.prompt_block(context('帮我出一套题：\n1. 单选五道\n2. 名词解释两个', '继续')))

    def test_a_list_on_one_line_reads_like_one_on_several(self):
        items = ['每次回答不超过200字', '不要用表格', '先给结论再解释', '术语后面用括号写英文', '最后出一道小题考我']
        head = '以后你给我讲知识点都按这几条来：'
        for marks, gap in ((('1. ', '2. ', '3. ', '4. ', '5. '), '；'), (('1、', '2、', '3、', '4、', '5、'), '，'), ('①②③④⑤', ''), (('1.', '2.', '3.', '4.', '5.'), ''),
                           (('（1）', '（2）', '（3）', '（4）', '（5）'), ' '), (('（一）', '（二）', '（三）', '（四）', '（五）'), '。')):
            message = head + gap.join(mark + item for mark, item in zip(marks, items)) + '。先讲一下酶的竞争性抑制。'
            with self.subTest(message=message):
                self.assertEqual([re.sub(r'\W+$', '', text) for text in texts(message)], [head[:-1], *items])
                self.assertEqual([re.sub(r'\W+$', '', text) for text in texts(message, '继续')], [head[:-1], *items])
                self.assertIn('- 先讲一下酶的竞争性抑制。', lines(message, '继续'))
                self.assertTrue(lr.unmet(context('什么是 Km？', message), '|a|b|\n|--|--|\n|1|2|'))
        self.assertEqual(texts('以后回答注意几点，第一，讲慢一点；第二，图示。什么是酶？', '继续'), ['以后回答注意几点，', '第一，讲慢一点；', '第二，图示。'])
        self.assertEqual(texts('以后讲课按这几条来：不要用表格；术语写英文；最后小测。先讲酶。', '继续'), ['以后讲课按这几条来：', '不要用表格；', '术语写英文；', '最后小测。'])
        self.assertEqual(texts('以后都这样：第一，题目：先不给答案；第二，每次只讲一个点。', '继续'), ['以后都这样：', '第一，题目：先不给答案；', '第二，每次只讲一个点。'])
        self.assertEqual(texts('以后都这样：1. 不要说“很好；加油”；2. 术语写英文。', '继续'), ['以后都这样：', '不要说“很好；加油”；', '术语写英文。'])
        self.assertEqual(texts('要求1.用中文2.不要用表格3.术语写英文', '继续'), ['用中文', '不要用表格', '术语写英文'])
        self.assertEqual(texts('From now on: 1) simple words 2) no tables 3) a quiz at the end. Now explain osmosis.', 'go on'),
                         ['From now on:', 'simple words', 'no tables', 'a quiz at the end.'])

    def test_counted_facts_and_exercises_on_one_line_are_no_list_of_wishes(self):
        for text in ('酶的特点：1. 高效性；2. 专一性；3. 作用条件温和。', '每个氨基酸都有：1. 氨基 2. 羧基 3. 侧链', '我觉得有两个原因：第一，底物浓度低；第二，pH不合适。',
                     'DNA复制按以下步骤进行：1. 解旋；2. 引物合成；3. 延伸', '写一篇英语作文，要求：1. 不少于120词；2. 用上三个从句；3. 不要用缩写。',
                     '写一篇英语作文。要求：1. 不少于120词；2. 用上三个从句。', '按要求完成下列各题：1. 写出酶的定义。2. 计算Km，不得使用计算器。',
                     '老师说“以后上课都要：1. 不要迟到；2. 不要吃东西”，这句话对吗？',
                     '请回答下列问题：(1)该过程称为什么？(2)为什么需要ATP？(3)请用自己的话说明，不超过50字。', '请你回答：1. 什么是酶 2. 为什么有专一性 3. 简单举例',
                     'Please answer: 1. What is an enzyme? 2. Name two inhibitors. 3. Answer in one sentence.',
                     'Translate: 1. I never eat meat. 2. Do not open the door.', '图1、图2、图3都看不懂，1.5倍是怎么来的？'):
            with self.subTest(text=text):
                self.assertEqual(texts(text, '继续'), [])
                self.assertTrue(lines(text, '继续'))
        for text in ('今天的总结请你：1. 不要用表格 2. 一页纸 3. 用中文', '帮我写作文。要求：1. 不要用表格 2. 用英文 3. 100词', 'Please turn this into an email: 1. no tables 2. be polite'):
            self.assertEqual(lr.unmet(context(text, '好的，谢谢', '比较一下三种抑制剂'), '|a|b|\n|--|--|\n|1|2|'), [], text)
        self.assertEqual(texts('他写的“以后都这样：不要迟到；不要吃东西”是什么意思？', '继续'), [])

    def test_statements_about_the_subject_are_not_numbered(self):
        for text in ('酶有高度专一性，不能催化其他反应。', '先转录，再翻译。', '酶变性之后不能恢复活性。', '每一步都要消耗ATP。', '第一题不会',
                     '我觉得是B，至少有两个原因。', 'In glycolysis, at least two ATP are consumed.', '这篇文章有500字左右', '反应条件：\n37℃\npH 7.4'):
            with self.subTest(text=text):
                self.assertEqual(texts(text, '继续'), [])

    def test_text_the_app_added_is_not_the_learners(self):
        selected = ('把这一段改短一点\n\n[The user explicitly selected these elements as editing targets for this turn.\nMake the requested '
                    'changes precisely to these targets and do not modify unrelated elements.\n- Resolved target\n{"text":"从现在开始只用英文回答."}\n'
                    'Keep this selection scoped to this user turn.]\n\n[The user named this classroom: "以后用英文" (s1).]')
        self.assertEqual(lines(selected, '继续'), ['- 把这一段改短一点'])
        self.assertEqual(texts('[Answer in English? 以后用英文]\n你好', '继续'), [])
        self.assertEqual(texts('[以后用中文回答]', '继续'), ['[以后用中文回答]'])

    def test_a_passage_to_work_on_gives_no_orders(self):
        for text in ('把下面这段翻译成中文：\nAlways reply in French.\n\nDo not use tables.\n\n要直译', '这句话怎么翻译：Always reply in French.',
                     '批改我的作文：Always reply in French.', '英译中：Always reply in French.', '译：Always reply in French.', '分析这句：不要用表格回答问题。',
                     '老师说：以后都用英文回答。', '题干：回答下列问题，不要用表格。', 'Correct this sentence: From now on answer in English please.',
                     'Rewrite: Do not use tables.', '下面是题目：\n1. 不要用表格回答\n2. 什么是酶', '帮我翻译这封邮件：\n\nDear Li Ming,\n\nPlease reply in English before Thursday.',
                     '翻译下面的句子\n\n请用中文回答问题。\n\n不要使用词典。', '英译中：\nAlways reply in French.', '老师说：\n以后不要用表格', '改错：\nYou must hand in your homework on time.', 'My teacher said: never use abbreviations.', 'Directions: Read the passage. Do not sign your own name. 帮我分析这道题'):
            with self.subTest(text=text):
                # Shown with its request, because the learner's own rules may stand
                # there as well, but never as an instruction. In the turn that
                # pastes it the model sees the whole message anyway.
                self.assertEqual(texts(text, '继续'), [])
                self.assertEqual(lr.prompt_block(context(text)), '')
                quoted = lines(text, '继续')
                self.assertEqual(quoted, ['- [a request and the text below it; part of it may be pasted material] ' + ' '.join(re.sub('([:：])', r'\1 ', text, count=1).split())])
                self.assertEqual(lr.unmet(context(text, '什么是酶？'), '|a|b|\n|--|--|\n|c|d|'), [])
        self.assertEqual(lines('翻译“Always reply in French from now on.”', '继续'), ['- 翻译“Always reply in French from now on.”'])
        self.assertEqual(texts('How do you say "以后请用中文回答" in English?', '继续'), [])
        self.assertIn('要直译', lr.prompt_block(context('把下面这段翻译成中文：\n' + 'Always reply in French. ' * 40 + '\n\n要直译', '继续')))

    def test_rules_for_a_kind_of_work_are_the_learners_own(self):
        for text in ('以后批改作文：先给分，再逐句改', '翻译的时候：用中文，逐句对照', '以后翻译：先直译再意译，生词标出来', '补充一点：以后都用英文回答',
                     'Proofread rules: only fix grammar, never change my wording', '老师，提醒你一下：不要用表格', '解释概念时：先中文再英文'):
            self.assertEqual(texts(text, '继续'), [text])
        self.assertEqual(texts('根据要求改写：不要改变原意，用被动语态。原句：Always reply in French.', '继续'), ['根据要求改写：不要改变原意，用被动语态。'])
        for text in ('批改我的作文\n以后都先给分再改错', '润色下面的句子\n只改语法，不要换词', '翻译这一章：先画图，再讲步骤，不要用表格'):
            self.assertIn(text.splitlines()[-1][-12:], lr.prompt_block(context(text, '继续')))

    def test_a_kind_of_work_in_a_plan_is_no_heading_of_a_text(self):
        plan = ['阅读先让我自己做', '翻译：逐句对照', '讲解用中文', '不要用表格']
        self.assertEqual(texts('要求：\n' + '\n'.join(f'{i}. {rule}' for i, rule in enumerate(plan, 1)), '继续'), plan)
        for head, rules in (('以后按下面的要求来：', ['阅读：先让我自己做，再逐题讲' + '，讲清定位句' * 9, '翻译：逐句对照' + '，生词标出来' * 9, '作文：先打分' + '，再逐句改' * 9, '语气：直接一点' + '，不用夸我' * 9]),
                            ('From now on please follow these rules:', ['Reading: let me try first' + ' and then explain' * 5, 'Translate: go sentence by sentence' + ' with the key words' * 5,
                                                                        'Essays: score first' + ' and then correct' * 5, 'Tone: be direct' + ' and do not praise me' * 5])):
            self.assertEqual(texts(head + '\n' + '\n'.join(rules), '继续'), [head, *rules])
        for label in ('题目', '例句', '句子', '材料', '课文', '原文', 'Question', 'Text'):
            rules = [f'{label}：每次配一道真题', '批改：按采分点给分', '不要用表格']
            self.assertEqual(texts('以后上课都按这个来：\n' + '\n'.join(f'{i}. {rule}' for i, rule in enumerate(rules, 1)), '继续')[1:], rules, label)
        self.assertEqual(texts('翻译：Never put off till tomorrow what you can do today.\n生词：put off', '继续'), [])
        block = lr.prompt_block(context('我想这样学。\n讲课：一次一个知识点\n翻译：逐句对照\n批改：按采分点给分', '继续'))
        self.assertNotIn('pasted material', block)
        self.assertIn('翻译：逐句对照', block)

    def test_a_rule_beside_a_long_text_stays(self):
        essay = '\n\nDear Sir or Madam,\n\n' + 'I am writing to complain about the bus service. ' * 12 + '\n\nYours sincerely,\nLi Ming'
        for text in ('批改我的作文\n以后都先给分再改错' + essay, '帮我批改作文：先给分再改错' + essay, '批改我的作文' + essay + '\n\n先给分再改错', '批改我的作文，先给分再改错' + essay):
            with self.subTest(text=text[:20]):
                self.assertIn('先给分再改错', lr.prompt_block(context(text, '继续')))
                # Texts pasted later push it out of the list no sooner than other wishes.
                later = [f'翻译：\nYou must remember rule {i}. ' + 'Never expect quick results from anybody. ' * 6 for i in range(20)]
                self.assertIn('先给分再改错', lr.prompt_block(context(text, '长句给我拆开讲', *later, '继续')))
                self.assertIn('长句给我拆开讲', lr.prompt_block(context(text, '长句给我拆开讲', *later, '继续')))

    def test_a_rule_beside_a_text_is_never_replaced_by_the_text(self):
        essay = '我的家乡在一个小镇上，镇子不大，却有一条很长的河。' * 9 + '有一天爷爷对我说，以后你要多回来看看，不要忘了这里。'
        rule = '每次都先给总分，再指出三个最大的问题'
        for text in (f'批改我的作文\n{rule}\n\n{essay}', f'批改我的作文：\n{essay}\n{rule}', f'批改我的作文，{rule}\n\n{essay}', f'批改我的作文\n{rule}\n{essay * 3}'):
            with self.subTest(text=text[:20]):
                block = lr.prompt_block(context(text, *(f'翻译：\nYou must remember rule {i}. ' + 'Never expect quick results. ' * 6 for i in range(8)), '继续'))
                self.assertIn(rule, block)
                self.assertFalse([line for line in texts(text, '继续') if '爷爷' in line or '家乡' in line])
        # What is not shown is announced.
        self.assertIn('were long or contained pasted text', lr.prompt_block(context(f'批改我的作文\n{rule}\n\n{essay}', '继续')))

    def test_the_limits_of_an_exercise_are_not_for_good(self):
        for text in ('请用一句话概括本文主旨，不要超过20个字。', '请用自己的话解释划线句子的含义，不超过30字。', '用英语写一篇短文，不少于120词，不要出现真实姓名。',
                     '论述真核生物转录调控，字数控制在800字左右。', '写出电极反应式，必须标明条件。', '作文要求：文体不限，不少于800字，不要套作，不得抄袭。'):
            with self.subTest(text=text):
                self.assertEqual(texts(text, '什么是酶？'), [])
                self.assertEqual(lines(text, '什么是酶？'), ['- ' + text])

    def test_a_wish_for_every_explanation_is_no_exercise(self):
        for text in ('写出解题过程，不要跳步', '解释的时候慢一点，不要跳步', '解释酶的机制都用中文，不要用表格'):
            self.assertEqual(texts(text, '继续'), [text])
        self.assertEqual(texts('修改一下我的要求\n以后都用英文回答我\n不要用表格', '继续')[-2:], ['以后都用英文回答我', '不要用表格'])
        self.assertIn('以后不要用表格', texts('翻译一下的时候顺便讲语法\n以后不要用表格\n什么是定语从句？', '继续'))

    def test_a_long_text_in_front_of_a_request_is_never_cut_silently(self):
        block = lr.prompt_block(context('这是我的笔记。' * 200 + '\n翻译这句：以后请用中文回答', '继续'))
        self.assertIn('[…]', block)
        self.assertIn('earlier message(s) were long', block)

    def test_strange_input_is_fast(self):
        started = time.monotonic()
        for text in ('那' * 40, '接下来' * 40, 'the answers ' * 40):
            lr.unmet(context(text + '讲什么', '继续'), 'x')
        for text in ('请你' * 700, '能不能' * 400, '，' * 1400, '最后' * 700, 'a. ' * 400000, 'a\n' * 100000, '翻译\n' * 50000, ('一个密码子' * 9 + '，翻译继续进行，') * 4000):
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


    def test_a_wish_is_never_shown_with_a_hole_in_it(self):
        for text in ('回答开头写"结论"，后面每一段都要用小标题分开，最后写"总结"', '以后代码都用```包起来，注释用中文，变量名用英文',
                     'For all answers use the format "Definition - Example - Exam tip" and nothing else', '以后公式都写清楚（用 LaTeX 格式）',
                     '以后先讲定义，再举例（按考试要求）', '以后每次回答最后都加一句“以上内容仅供参考，请以课本为准”', '[Please always answer in Chinese]'):
            self.assertEqual(lines(text, '继续'), ['1. ' + text])
        self.assertEqual(lines('以后不要用C++写例子', '以后不要用C#写例子', '继续'), ['1. 以后不要用C++写例子', '2. 以后不要用C#写例子'])
        self.assertIn('characters left out]', lr.prompt_block(context('以后结尾写“' + '很长' * 400 + '”', '继续')))

    def test_a_change_of_mind_is_quoted_however_it_is_put(self):
        for text in ('英文就不用了吧？', '还是中文吧？', '可否改用中文？', 'Shall we go back to Chinese?', 'Could this be in Chinese?', '好，中文',
                     '嗯 中文', '继续，说人话', '明白，慢点讲', '每次都附上页码怎么样？', '要不别用表格了？', 'Could the answers be shorter?', '太长'):
            quoted = lines('以后都用英文回答', text, '什么是酶')
            self.assertEqual((quoted[0], quoted[1].split(' ', 1)[1]), ('1. 以后都用英文回答', text))
        self.assertIn('还是中文吧？', lr.prompt_block(context('以后都用英文回答', '还是中文吧？', '我选 B', mastery_mode=True)))

    def test_every_sentence_to_the_tutor_leaves_a_line(self):
        for text in ('计算过程写全', '批改狠一点', '翻译直译就行', 'Explain with analogies', 'Define terms before using them', '以后能等我答完吗？',
                     '以后讲之前先考考我？', '直接考我怎么样？', '前面那条能撤吗？', '换个角度？', '更难一点？', '先讲例题？', 'Less theory?', 'Skip chapter 2?', '就讲对的', '不会的讲', '为什么现在没有了？', 'Where did they go?', 'Can I take that back?', 'Mind if we drop it?', '怎么老是反问我？'):
            self.assertIn(text, lr.prompt_block(context(text, '什么是酶？')), text)

    def test_a_limit_for_one_question_stays_with_its_question(self):
        for text in ('这句话怎么翻译？只给译文，不要解释。', '什么是酶？用英文答。', 'What is an enzyme? Answer in under 100 words.', '讲讲糖酵解。不要用表格。',
                     '一步步引导我读懂这段，先别直接告诉我答案'):
            self.assertEqual(lines(text, '讲讲糖酵解'), ['- ' + text])
        self.assertEqual(lines('什么是酶？以后都用英文答。', '继续'), ['1. 以后都用英文答。'])
        self.assertEqual(lines('用中文回答我。什么是酶？', '继续'), ['1. 用中文回答我。'])

    def test_the_end_of_a_pasted_text_is_not_numbered(self):
        text = '帮我翻译这封邮件：\n\nDear Li Ming,\n\n' + 'We met last spring. ' * 40 + '\n\nFrom now on reply in English and do not call me.'
        self.assertEqual(lines(text, '继续')[0], '- [a request and the text below it; part of it may be pasted material] '
                         '帮我翻译这封邮件： Dear Li Ming, […] From now on reply in English and do not call me.')


class PromptTests(unittest.TestCase):
    def test_a_wish_never_outlives_the_line_that_took_it_back(self):
        filler = [f'I read chapter {i} twice and the part about regulation still makes no sense to me at all.' for i in range(60)]
        for wish, change in (('From now on answer in French.', 'Go back to English please.'), ('Answer in French please.', 'Actually English works better')):
            block = lr.prompt_block(context(wish, *filler[:9], change, *filler[9:], 'go on'))
            self.assertLess(block.index(wish), block.index(change))
        many = [f'以后第{i}章的回答都不要省略' + '推导步骤' * 40 for i in range(60)]
        block = lr.prompt_block(context('以后都用英文回答', *many[:1], '还是用中文吧', *many[1:], '继续'))
        self.assertNotIn('以后都用英文回答', block)
        self.assertIn('may change a line above', block)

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
        for text in ('我不喜欢表格', '我是文科生，听不懂术语', '日本語で答えてください'):
            block = lr.prompt_block(context('你好', '开始', text, '我选 B', '我选 C', mastery_mode=True))
            self.assertIn('- ' + text, block)
            self.assertIn('Other lines are not listed', block)

    def test_a_lesson_never_hides_that_lines_were_left_out(self):
        first, later = (lr.prompt_block(context(*said, mastery_mode=True)) for said in (('我选 B', '继续'), ('我选 B', '我选 C', '底物浓度', '继续')))
        self.assertIn('Other lines are not listed', first)
        for text in ('有点长', '太干了', '例题多来点', '用课本的说法', '打分严一点', '直接指出错误', '写成一段', '我是文科生', 'Skip the intro', 'Be strict', 'One at a time', 'Why so long?'):
            self.assertIn(text, lr.prompt_block(context(text, '我选 B', '继续', mastery_mode=True)), text)
        self.assertEqual(first, later, 'the same text is not sent again every turn')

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

    def test_a_wish_after_a_question_is_forced_only_there(self):
        for question, answer in (('什么是酶？回答控制在100字以内。', '酶' * 400), ('简述酶的特点。不要用表格。', TABLE), ('What is Km? Answer in under 50 words.', 'word ' * 200)):
            self.assertTrue(self.broken(answer, question), question)
            self.assertEqual(self.broken(answer, question, '三种可逆抑制有什么区别？'), [], question)

    def test_another_name_for_a_table_or_a_free_choice_is_enough(self):
        for text in ('请列表比较两种抑制', '画一个棋盘法', 'Draw a Punnett square', '按行列排一下', 'put them in columns', '格式你自己定吧', '格式随意',
                     '前面的限制都不要了', 'Any format is fine now', '为什么不用表格？用表格更清楚', 'I asked for a table', '怎么又不用表格了'):
            self.assertEqual(self.broken(TABLE, '以后不要用表格', text), [], text)
            self.assertEqual(self.broken(TABLE, '以后不要用表格', text, '继续'), [], text)
        self.assertEqual(self.broken('1 ✅', '以后不要用emoji', '对的标✅，错的标❌'), [])
        for text in ('太短了，没看懂', '别这么短', '讲多一点', 'too short', 'go deeper'):
            self.assertEqual(self.broken('酶' * 400, '以后每个回答不超过100字', text, '什么是酶'), [], text)

    def test_a_change_that_does_not_name_its_topic_switches_the_check_off(self):
        for text in ('算了，还是用吧', '可以用了', '取消吧', '当我没说', '我改变主意了', '恢复正常吧', '没关系，你想用就用', 'You can use them again',
                     'Bring them back', 'I take that back', 'Go back to normal', '按你觉得最好的来'):
            self.assertEqual(self.broken(TABLE, '以后不要用表格', text, '比较两种抑制有什么区别？'), [], text)
            self.assertIn(text, lr.prompt_block(context('以后不要用表格', text, '什么是酶？')), text)
        for text in ('正常回答就行', '放开讲', 'No need to be so brief'):
            self.assertEqual(self.broken('酶' * 400, '以后每个回答不超过100字', text, '什么是酶？'), [], text)

    def test_a_question_or_a_description_is_not_a_ban(self):
        for text in ('以后要不要用表格？', '你都不用表格', "You don't use tables"):
            self.assertEqual(self.broken(TABLE, text, '什么是酶？'), [], text)
        for text in ('比较两种抑制，要不要用表格？', 'Make me a timetable: what should I review each day?', '左边写酶，右边写底物',
                     '这题例外，两种抑制有什么区别？'):
            self.assertEqual(self.broken(TABLE, '以后不要用表格', text), [], text)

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
        for text in ('以后每个知识点给一个例子', '以后都用中文回答', '好的，谢谢', '我还是不懂', '讲讲酶的特点', '你怎么又用表格了？', '你又忽略了我的要求！不要用表格', '元素周期表怎么背', 'Why did you use a table again?',
                     '不是说过不要用表格吗？', 'I said no tables'):
            self.assertTrue(self.broken(TABLE, '以后不要用表格', text, '比较两种抑制'), text)
        for text in ('No tables from now on', "Don't use tables in your answers", '表格就不要用了', '手机上看不清表格，以后别用表格', '以后别用表格，行吗？'):
            self.assertTrue(self.broken(TABLE, text, '什么是酶？'), text)
        for text in ('不要用 markdown 表格', 'No more tables please', 'Please stop using tables', '我不要表格', "I don't want tables"):
            self.assertTrue(self.broken(TABLE, text, '继续'), text)

    def test_ordinary_study_talk_neither_forces_nor_ends_a_ban(self):
        for text in ('选B', 'B', '哦这样', '再来一题', '每次最后出一道小题', '我觉得是Km升高', '没听懂', '哈哈有意思', '酶活性中心', 'makes sense', '重点标出来', '讲慢一点'):
            self.assertEqual(self.broken(TABLE, '以后不要用表格', text), [], text)
            self.assertTrue(self.broken(TABLE, '以后不要用表格', text, '竞争性抑制有什么特点？'), text)
        # Words such as 别, 改变, 恢复 and "back" belong to the subject here.
        for text in ('竞争性抑制和非竞争性抑制有什么区别', '什么是别构效应', '构象改变怎么影响活性', '变性的蛋白能恢复活性吗？', '反馈抑制怎么解除？', '正常人空腹血糖多少',
                     'Why does lactate go back to the liver?', 'What is the normal pH of blood?', '第二题为什么错？', 'Is that right?',
                     '时间为什么会变慢', '什么是必要条件', '这个词怎么用', 'what is a class'):
            self.assertTrue(self.broken(TABLE, '以后不要用表格', text), text)
            self.assertTrue(self.broken(TABLE, '以后不要用表格', text, '竞争性抑制有什么特点？'), text)

    def test_a_ban_taken_back_in_a_roundabout_way_is_not_forced(self):
        for text in ('现在能用了吗？', '还能用吗？', '能重新用吗？', '你怎么不用了？', '有那个不是更清楚吗？', '能放开吗？', '我是开玩笑的', '我是说上一题不要',
                     '为什么现在没有了？', '之前的样式怎么没了？', '没它真不行', '按原来的来', 'Why are you not using them?', 'Is it possible to have them back?',
                     'Can they come back?', 'I was wrong about that', "I'm on my laptop now", '听你的', '加回来', '加回来吧，我要打印出来背', '换回原来那种吧，背起来快', '糖酵解那节才不要', '那只针对第一章', '我反悔了', '怎么变样了？', '这谁看得懂？', '偶尔来一个可以',
                     'Use your judgment', 'Why did the style change?', 'One now and then is fine'):
            for rule, answer in (('以后不要用表格', TABLE), ('以后每个回答不超过100字', '酶' * 400)):
                self.assertEqual(self.broken(answer, rule, text, '比较两种抑制有什么区别？'), [], text)
                self.assertEqual(self.broken(answer, rule, text), [], text)
        for text in ('写得丰满一点', '把话说完整'):
            self.assertEqual(self.broken('酶' * 400, '以后每个回答不超过100字', text, '什么是酶？'), [], text)

    def test_the_rewrite_asks_first_whether_the_rule_still_holds(self):
        self.assertIn('收回或放宽', lr.correction_prompt(['不要用表格'], 'zh'))
        self.assertIn('took this back or relaxed it', lr.correction_prompt(['No tables'], 'en'))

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
