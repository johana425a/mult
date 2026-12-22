"""Maths that a model writes into JSON reaches the learner as it was written."""
import json

import pytest

from deeptutor.agents._shared.json_output import extract_json_object
from deeptutor.agents.question.pipeline import QuestionPipeline
from deeptutor.services.llm.provider_core.tool_arguments import load_tool_arguments
from deeptutor.services.memory.consolidator.parse import parse_action
from deeptutor.utils.json_parser import parse_json_response
from deeptutor.utils.latex_text import restore_latex

MATHS = [
    r'求 $\frac{1}{2}$ 的值',                                   # valid JSON that decodes to a form feed
    r'角 $\theta$ 与 $\beta$，$a\times b$，$\rho$',
    r'$x \neq y$，$\nu = 3$，$\tan x$，$\nabla f$',
    r'$\left(\frac{a}{b}\right)$ 与 $\text{pH}$',
    r'$\sqrt{x} + \alpha\times\beta + \frac{1}{2}$',            # invalid JSON
    r'$\begin{pmatrix}1 & 2 \\ 3 & 4\end{pmatrix}$ 与 $\pi$',
]
READERS = {
    'answers of every feature': lambda text: parse_json_response(text)['question'],
    'visualize and animations': lambda text: extract_json_object(text)['question'],
    'quiz questions': lambda text: QuestionPipeline._parse_quiz_payload(text)['question'],
    'tool arguments': lambda text: load_tool_arguments(text)['question'],
}


@pytest.mark.parametrize('reader', READERS)
@pytest.mark.parametrize('maths', MATHS)
def test_unescaped_maths_is_read_as_written(maths, reader):
    assert READERS[reader]('{"question": "' + maths + '"}') == maths


@pytest.mark.parametrize('reader', READERS)
@pytest.mark.parametrize('text', [*MATHS, '第一行\n第二行\t表格\r\nnew line\ttext\nnext', 'a\ne\nu\ni', 'C:\\temp\\new', 'print("a\\nb")'])
def test_correctly_escaped_text_is_never_changed(text, reader):
    assert READERS[reader](json.dumps({'question': text}, ensure_ascii=False)) == text


def test_one_unescaped_formula_does_not_lose_the_other_questions():
    text = '```json\n{"questions": [{"q": "一"}, {"q": "$\\sqrt{2}$"}, {"q": "三"}]}\n```'
    expected = {'questions': [{'q': '一'}, {'q': r'$\sqrt{2}$'}, {'q': '三'}]}
    assert parse_json_response(text) == expected
    assert parse_json_response('下面是题目：\n' + text.strip('`json') + '\n希望有帮助') == expected
    assert extract_json_object(text) == expected


def test_a_memory_action_with_maths_is_kept():
    action = parse_action(r'{"action": "add", "args": {"text": "会用 $\sqrt{x}$ 和 $\frac{a}{b}$"}}')
    assert action is not None and action.arg('text') == r'会用 $\sqrt{x}$ 和 $\frac{a}{b}$'


def test_a_fallback_is_returned_as_the_same_object():
    fallback = {'kept': 1}
    assert parse_json_response('不是 JSON', fallback=fallback) is fallback
    assert parse_json_response('', fallback=None) is None


def test_ordinary_whitespace_is_not_mistaken_for_maths():
    for text in ('列\tan apple', '下一行\nu = 3', '$5\nu 和 $6 一起', '$$\nu = v\n$$', 'x = 1\neq = 2', '回车\rright now'):
        assert restore_latex(text) == text
