"""A model that writes its tool calls or reasoning into the answer text."""
import asyncio
import json
from types import SimpleNamespace

import pytest

from deeptutor.services.llm.provider_core.base import LLMResponse, ToolCallRequest
from integration.model_text_protocols import SURFACE_CALL, AnswerReader, for_host, host_response
from integration.unified_model_runtime import UnifiedModelRuntime


def tool(name, /, **properties):
    return {'type': 'function', 'function': {'name': name, 'parameters': {'type': 'object', 'properties': properties}}}


TOOLS = [tool('web_search', query={'type': 'string'}, limit={'type': 'integer'}, tags={'type': 'array'}),
         tool(SURFACE_CALL, name={'type': 'string'}, arguments={'type': 'object'})]
SEARCH = ('web_search', {'query': '米氏方程', 'limit': 3})
WRITTEN = {
    'DeepSeek V3.2': '<｜DSML｜function_calls>\n<｜DSML｜invoke name="web_search">\n'
        '<｜DSML｜parameter name="query" string="true">米氏方程</｜DSML｜parameter>\n'
        '<｜DSML｜parameter name="limit" string="false">3</｜DSML｜parameter>\n'
        '</｜DSML｜invoke>\n</｜DSML｜function_calls>',
    'DeepSeek V3.1': '<｜tool▁calls▁begin｜><｜tool▁call▁begin｜>web_search<｜tool▁sep｜>'
        '{"query": "米氏方程", "limit": 3}<｜tool▁call▁end｜><｜tool▁calls▁end｜>',
    'DeepSeek V3': '<｜tool▁calls▁begin｜><｜tool▁call▁begin｜>function<｜tool▁sep｜>web_search\n'
        '```json\n{"query": "米氏方程", "limit": 3}\n```<｜tool▁call▁end｜><｜tool▁calls▁end｜>',
    'Kimi K2': '<|tool_calls_section_begin|><|tool_call_begin|>functions.web_search:0<|tool_call_argument_begin|>'
        '{"query": "米氏方程", "limit": 3}<|tool_call_end|><|tool_calls_section_end|>',
    'Hermes and Qwen': '<tool_call>\n{"name": "web_search", "arguments": {"query": "米氏方程", "limit": 3}}\n</tool_call>',
    'Qwen without the closing tag': '<tool_call>\n{"name": "web_search", "arguments": {"query": "米氏方程", "limit": 3}}',
    'Qwen Coder': '<tool_call>\n<function=web_search>\n<parameter=query>\n米氏方程\n</parameter>\n'
        '<parameter=limit>\n3\n</parameter>\n</function>\n</tool_call>',
    'GLM': '<tool_call>web_search\n<arg_key>query</arg_key>\n<arg_value>米氏方程</arg_value>\n'
        '<arg_key>limit</arg_key>\n<arg_value>3</arg_value>\n</tool_call>',
    'MiniMax': '<minimax:tool_call>\n<invoke name="web_search">\n<parameter name="query">米氏方程</parameter>\n'
        '<parameter name="limit">3</parameter>\n</invoke>\n</minimax:tool_call>',
}


def read(text, size=0, tools=TOOLS):
    """The answer in chunks of ``size`` characters: visible text, reasoning, calls."""
    reader = AnswerReader(tools)
    parts = []
    for start in range(0, len(text), size or max(len(text), 1)):
        parts += reader.feed(text[start:start + (size or len(text))])
    rest, calls = reader.finish()
    joined = {kind: ''.join(value for part, value in parts + rest if part == kind) for kind in ('content', 'reasoning')}
    return joined['content'], joined['reasoning'], calls


@pytest.mark.parametrize('size', [0, 1, 7])
@pytest.mark.parametrize('form', WRITTEN)
def test_a_call_written_as_text_runs_and_is_never_shown(form, size):
    content, _, calls = read('先查一下 a < b 的情况。\n' + WRITTEN[form], size)
    assert calls == [SEARCH]
    assert content.strip() == '先查一下 a < b 的情况。'


@pytest.mark.parametrize('size', [0, 1, 7])
def test_several_calls_keep_their_order(size):
    one, two = WRITTEN['Hermes and Qwen'], WRITTEN['Hermes and Qwen'].replace('米氏方程', '抑制剂')
    content, _, calls = read(one + '\n' + two, size)
    assert [arguments['query'] for _, arguments in calls] == ['米氏方程', '抑制剂']
    assert content == ''


@pytest.mark.parametrize('size', [0, 1, 7])
@pytest.mark.parametrize('text', [
    '工具调用写作 `<tool_call>{"name": "web_search", "arguments": {}}</tool_call>`，由程序执行。',
    '例子：\n```xml\n<tool_call>{"name": "web_search", "arguments": {}}</tool_call>\n```\n以上是格式。',
    '当 $x<|y|$ 时，List<T> 与 a<b 都不是标签。结尾 <',
    '标签 `<think>` 里是推理过程，<think> 之后的内容也要保留。',
    '<tool_call> 这个标签没有内容',
    '<b>粗体</b>开头',
])
def test_text_about_markup_reaches_the_learner_unchanged(text, size):
    assert read(text, size) == (text, '', [])


@pytest.mark.parametrize('size', [0, 1, 7])
def test_leading_reasoning_is_not_part_of_the_answer(size):
    assert read('\n<think>\n先想 a < b。\n</think>\n\n答案是酶。', size) == ('答案是酶。', '\n先想 a < b。\n', [])
    content, reasoning, calls = read('<think>要查资料</think>' + WRITTEN['GLM'], size)
    assert (content, reasoning, calls) == ('', '要查资料', [SEARCH])
    # Without tools the reasoning is still split, and call markup is plain text.
    assert read('<think>想</think>' + WRITTEN['GLM'], size, []) == (WRITTEN['GLM'], '想', [])


@pytest.mark.parametrize(('declared', 'written', 'value'), [
    ({'type': 'boolean'}, 'false', False),
    ({'type': 'integer'}, '3', 3),
    ({'type': 'integer'}, '3.0', 3),
    ({'type': 'number'}, '0.5', 0.5),
    ({'type': ['integer', 'null']}, 'null', None),
    ({'type': 'array'}, '["a", "b"]', ['a', 'b']),
    # What is no such value stays as it was written.
    ({'type': 'boolean'}, '不确定', '不确定'),
    ({'type': 'boolean'}, '1', '1'),
    ({'type': 'integer'}, '3.5', '3.5'),
    ({'type': 'number'}, 'NaN', 'NaN'),
    # Text that looks like a number is still text.
    ({'type': 'string'}, '2024', '2024'),
    ({'type': ['string', 'integer']}, '2024', '2024'),
    ({}, 'false', 'false'),
])
def test_a_value_marked_as_text_gets_the_type_that_the_tool_declares(declared, written, value):
    call = ('<｜DSML｜function_calls>\n<｜DSML｜invoke name="web_search">\n'
            f'<｜DSML｜parameter name="deep" string="true">{written}</｜DSML｜parameter>\n'
            '</｜DSML｜invoke>\n</｜DSML｜function_calls>')
    _, _, calls = read(call, tools=[tool('web_search', deep=declared)])
    assert calls == [('web_search', {'deep': value})]
    assert type(calls[0][1]['deep']) is type(value)


def test_latex_in_written_arguments_survives():
    text = r'<tool_call>{"name": "web_search", "arguments": {"query": "\frac{a}{b} 与 \theta"}}</tool_call>'
    assert read(text)[2] == [('web_search', {'query': r'\frac{a}{b} 与 \theta'})]


def test_teaching_tools_called_by_name_go_through_their_entry():
    assert for_host('rag', {'query': '酶'}, TOOLS) == (SURFACE_CALL, {'name': 'rag', 'arguments': {'query': '酶'}})
    assert for_host('web_search', {'query': '酶'}, TOOLS) == ('web_search', {'query': '酶'})
    # Outside a tutor turn there is no such entry, and a name stays as it is.
    assert for_host('rag', {'query': '酶'}, TOOLS[:1]) == ('rag', {'query': '酶'})


@pytest.mark.parametrize('arguments', [
    {'name': 'rag', 'arguments': {'query': '酶'}},
    {'name': 'rag', 'arguments': '{"query": "酶"}'},
    {'name': 'rag', 'query': '酶'},
])
def test_the_arguments_of_a_teaching_tool_are_always_an_object(arguments):
    assert for_host(SURFACE_CALL, arguments, TOOLS) == (SURFACE_CALL, {'name': 'rag', 'arguments': {'query': '酶'}})


def test_arguments_that_cannot_be_read_stay_visible_to_the_host():
    # The Host names the mistake to the model, which can then correct it.
    broken = {'name': 'rag', 'arguments': '不是对象'}
    assert for_host(SURFACE_CALL, broken, TOOLS) == (SURFACE_CALL, broken)


def test_structured_calls_win_over_the_same_calls_in_the_text():
    response = LLMResponse('', [ToolCallRequest('call-1', 'web_search', {'query': '酶'})], finish_reason='tool_calls')
    result = host_response(response, [SEARCH], TOOLS)
    assert [(call.id, call.arguments) for call in result.tool_calls] == [('call-1', {'query': '酶'})]


@pytest.fixture
def anyio_backend():
    return 'asyncio'


def runtime_answering(text, chunk):
    class Runtime(UnifiedModelRuntime):
        def authorize(self, body, authorization):
            return SimpleNamespace(snapshot={'model': 'fixture'})

        async def invoke(self, lease, body, *, on_content=None, on_reasoning=None):
            for start in range(0, len(text), chunk):
                await asyncio.sleep(0)
                if on_content:
                    await on_content(text[start:start + chunk])
            return LLMResponse(text)
    return Runtime()


@pytest.mark.anyio
async def test_the_host_receives_structured_calls_in_both_transports():
    text = '<think>先想</think>查一下。' + WRITTEN['DeepSeek V3.2']
    runtime = runtime_answering(text, 5)
    whole = json.loads((await runtime.completion({'tools': TOOLS}, '')).body)['choices'][0]
    streamed = await runtime.completion({'tools': TOOLS, 'stream': True}, '')
    frames = [json.loads(frame.removeprefix('data: ')) for frame in [frame async for frame in streamed.body_iterator]
              if frame.startswith('data: {')]
    deltas = [frame['choices'][0]['delta'] for frame in frames]
    joined = {key: ''.join(delta.get(key) or '' for delta in deltas) for key in ('content', 'reasoning_content')}
    calls = [call for delta in deltas for call in delta.get('tool_calls') or []]
    assert joined == {'content': '查一下。', 'reasoning_content': '先想'}
    assert frames[-1]['choices'][0]['finish_reason'] == whole['finish_reason'] == 'tool_calls'
    assert whole['message']['content'] == '查一下。' and whole['message']['reasoning_content'] == '先想'
    for call in (calls[0], whole['message']['tool_calls'][0]):
        assert call['function']['name'] == 'web_search'
        assert json.loads(call['function']['arguments']) == SEARCH[1]
