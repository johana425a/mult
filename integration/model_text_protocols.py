"""Tool calls and reasoning that a model writes into its answer text.

Some deployments do not turn a model's own markup into structured fields.
DeepSeek, Kimi, GLM, MiniMax and Qwen then send their tool calls as text, and
several models send their reasoning between ``<think>`` tags. The Host only
knows the structured form: it showed the markup to the learner as the answer,
and the tool never ran. DeepTutor's own loop reads both, but the Host does not
run that loop, so the same reading happens here, where all its requests pass.
"""
from __future__ import annotations

import re
import secrets

SURFACE_CALL = 'invoke_surface_tool'
_WORDS = ('dsml', 'tool_call', 'tool▁call', 'function_call', 'function=', 'invoke name', 'minimax:tool_call')
_START = re.compile(r'<[|｜]{0,2}(?:dsml|(?:minimax:)?tool[_▁]call|function_calls?\b|function=|invoke\s+name)', re.IGNORECASE)
_CALLS = (
    # DeepSeek V3 and V3.1
    re.compile(r'<[|｜]tool▁call▁begin[|｜]>(?:function<[|｜]tool▁sep[|｜]>)?(?P<name>[^<\n]+?)\s*(?:<[|｜]tool▁sep[|｜]>|\n)\s*'
               r'(?:```(?:json)?\s*)?(?P<args>\{.*?\})\s*(?:```\s*)?<[|｜]tool▁call▁end[|｜]>', re.DOTALL),
    # Kimi K2
    re.compile(r'<\|tool_call_begin\|>\s*(?P<name>[^<\s]+?)(?::\d+)?\s*<\|tool_call_argument_begin\|>\s*'
               r'(?P<args>\{.*?\})\s*<\|tool_call_end\|>', re.DOTALL),
    # Hermes and Qwen (JSON), GLM (arg_key and arg_value), Qwen Coder (function=)
    re.compile(r'<tool_call>(?P<body>.*?)(?P<closed></tool_call>)?(?(closed)|\Z)', re.DOTALL),
    re.compile(r'(?P<body><function=.*?</function>)', re.DOTALL),
)
_ENVELOPE = re.compile(r'</?[|｜]{0,2}(?:DSML[|｜]{1,2})?(?:minimax:)?(?:tool[_▁]calls?|function_calls?)'
                       r'(?:[_▁]section)?(?:[_▁](?:begin|end))?[|｜]{0,2}\s*>', re.IGNORECASE)
_FUNCTION = re.compile(r'<function=(?P<name>[^>\s]+)\s*>(?P<body>.*?)(?:</function>|\Z)', re.DOTALL)
_PARAMETER = re.compile(r'<parameter=(?P<key>[^>\s]+)\s*>\n?(?P<value>.*?)\n?</parameter>', re.DOTALL)
_GLM_NAME = re.compile(r'\s*(?P<name>[A-Za-z_][\w.-]*)\s*(?=<arg_key>|\Z)', re.ASCII)
_GLM_ARGUMENT = re.compile(r'<arg_key>\s*(?P<key>.*?)\s*</arg_key>\s*<arg_value>(?P<value>.*?)</arg_value>', re.DOTALL)


def _object(value):
    """The JSON object in ``value``, repaired as native arguments are, or ``None``."""
    from deeptutor.services.llm.provider_core.tool_arguments import load_tool_arguments
    if isinstance(value, str):
        value = load_tool_arguments(value) if value.lstrip().startswith('{') else None
    return value if isinstance(value, dict) else None


def _tool_names(tools):
    return {str((tool.get('function') or {}).get('name') or '') for tool in tools or [] if isinstance(tool, dict)} - {''}


def _body_call(body, closed, schemas):
    """``(name, arguments)`` of one ``<tool_call>`` body, or ``None``."""
    from deeptutor.agents.loop.dsml_tool_calls import _coerce_param_value
    value = _object(body.strip())
    if value is not None:
        arguments = value.get('arguments', value.get('parameters', {}))
        arguments = _object(arguments) if arguments else {}
        return (str(value['name']), arguments) if value.get('name') and arguments is not None else None
    function = _FUNCTION.search(body)
    found = function or _GLM_NAME.match(body)
    if not found or not function and not closed and '<arg_key>' not in body:
        return None
    known = schemas.get(found['name'], {})
    pairs = _PARAMETER.finditer(function['body']) if function else _GLM_ARGUMENT.finditer(body)
    return found['name'], {pair['key']: _coerce_param_value(pair['value'], '', known.get(pair['key'])) for pair in pairs}


def read_tool_calls(text, tools):
    """``([(name, arguments)], remaining text)``; without a call the text stays as it is."""
    from deeptutor.agents.loop.dsml_tool_calls import _parameter_schemas, extract_dsml_tool_calls
    parsed, rest = extract_dsml_tool_calls(text, tools)
    if parsed:
        return [(call['name'], _object(call['arguments']) or {}) for call in parsed], _ENVELOPE.sub('', rest).strip()
    schemas = _parameter_schemas(tools)
    for pattern in _CALLS:
        calls, rest, end = [], '', 0
        for match in pattern.finditer(text):
            fields = match.groupdict()
            if 'body' in fields:
                call = _body_call(fields['body'], fields.get('closed'), schemas)
            else:
                arguments = _object(fields['args'])
                call = None if arguments is None else (fields['name'].strip(), arguments)
            if call:
                calls.append((call[0].removeprefix('functions.'), call[1]))
                rest, end = rest + text[end:match.start()], match.end()
        if calls:
            return calls, _ENVELOPE.sub('', rest + text[end:]).strip()
    return [], text


def for_host(name, arguments, tools):
    """The call the Host can run: a teaching tool goes through its one entry.

    The prompts name teaching tools directly, so models call them directly too,
    and the Host only answered ``unknown tool``. Models also leave out the
    ``arguments`` object of the entry, or send it as a string.
    """
    names = _tool_names(tools)
    if SURFACE_CALL not in names or not isinstance(arguments, dict):
        return name, arguments
    if name not in names:
        return SURFACE_CALL, {'name': name, 'arguments': arguments}
    if name == SURFACE_CALL and not isinstance(arguments.get('arguments'), dict):
        inner = _object(arguments.get('arguments'))
        if inner is None and not arguments.get('arguments'):
            inner = {key: value for key, value in arguments.items() if key not in ('name', 'arguments')}
        if inner is not None:
            arguments = {'name': arguments.get('name'), 'arguments': inner}
    return name, arguments


class AnswerReader:
    """Split one model answer into visible text, reasoning and tool calls.

    Text goes out as it arrives. Only from the first tag that can open a tool
    call is it held back, until the end shows whether it was one. Markup inside
    a code block or inline code is something the answer explains, never a call.
    """

    def __init__(self, tools):
        self.tools = tools if _tool_names(tools) else None
        self._opening = ''      # start of the answer, while it may still be a <think> block
        self._part = 'start'    # start, reasoning, after (nothing but blanks since), answer
        self._shown = []
        self._held = ''
        self._markup = False

    def feed(self, text):
        """``[(kind, text)]`` with ``kind`` ``content`` or ``reasoning``."""
        result = []
        if self._part != 'answer':
            text = self._leading_reasoning(self._opening + text, result)
        if self._part == 'answer':
            text = self._visible(text)
            if text:
                result.append(('content', text))
        return result

    def _leading_reasoning(self, text, result):
        # Only a block that opens the answer is reasoning. An answer that
        # explains the tag further on keeps every word.
        from deeptutor.runtime.agentic.think_stream import THINK_CLOSE_RE, THINK_OPEN_RE
        while True:
            if self._part == 'reasoning':
                close = THINK_CLOSE_RE.search(text)
                cut = close.start() if close else text.rfind('<')
                if not close and not (cut >= 0 and '>' not in text[cut:] and len(text) - cut < 24):
                    cut = len(text)
                if text[:cut]:
                    result.append(('reasoning', text[:cut]))
                if not close:
                    self._opening = text[cut:]
                    return ''
                self._part, text = 'after', text[close.end():]
            if self._part == 'after':
                text = text.lstrip()
            stripped = text.lstrip()
            opening = THINK_OPEN_RE.match(stripped)
            if opening:
                self._part, text = 'reasoning', stripped[opening.end():]
                continue
            tag = re.sub(r'\s', '', stripped[:24]).lower()
            if not stripped or (len(stripped) < 24 and '>' not in tag and (
                    '<thinking'.startswith(tag) or tag.startswith('<think'))):
                self._opening = text
                return ''
            self._part, self._opening = 'answer', ''
            return text

    def _in_code(self, position):
        before = ''.join(self._shown) + self._held[:position]
        return before.count('```') % 2 == 1 or before.endswith('`')

    def _visible(self, text):
        if self.tools is None:
            return text
        self._held += text
        if self._markup:
            return ''
        cut = None
        for start in _START.finditer(self._held):
            if not self._in_code(start.start()):
                self._markup, cut = True, start.start()
                break
        if cut is None:
            cut = self._held.rfind('<')
            opening = self._held[cut + 1:].lstrip('|｜').lower() if cut >= 0 else None
            if opening is None or not any(word.startswith(opening) for word in _WORDS):
                cut = len(self._held)
        visible, self._held = self._held[:cut], self._held[cut:]
        self._shown.append(visible)
        return visible

    def finish(self):
        """``(remaining [(kind, text)], [(name, arguments)])`` once the answer has ended."""
        result, opening = [], self._opening
        self._opening = ''
        if self._part == 'reasoning' and opening:
            result.append(('reasoning', opening))
        elif opening.strip() or self._part == 'start' and opening:
            result.append(('content', opening))
        calls, rest = read_tool_calls(self._held, self.tools) if self._markup else ([], self._held)
        self._held = ''
        return result + ([('content', rest)] if rest else []), calls


def host_response(response, calls, tools):
    """``response`` with the tool calls the Host can run."""
    from deeptutor.services.llm.provider_core.base import ToolCallRequest
    if response.tool_calls:
        # A provider that sends the structured form too has the better copy.
        for call in response.tool_calls:
            call.name, call.arguments = for_host(call.name, call.arguments, tools)
    elif calls:
        response.tool_calls = [ToolCallRequest('call_' + secrets.token_hex(12), *for_host(name, arguments, tools))
                               for name, arguments in calls]
        response.finish_reason = 'tool_calls'
    return response


def calls_for_host(text, tools, calls):
    """What the Host asks for after an answer that it read from the provider itself (ADR 0100).

    ``calls`` carry the arguments as the model wrote them, and ``text`` is the
    held end of the answer that may be markup. A structured call is the better copy.
    """
    import json
    written, rest = read_tool_calls(text, tools) if text else ([], '')
    if calls:
        from deeptutor.services.llm.provider_core.tool_arguments import load_tool_arguments
        written = []
        for call in calls:
            arguments = load_tool_arguments(call['arguments']) if call.get('arguments') else {}
            written.append((call['name'], arguments if isinstance(arguments, dict) else {'raw': call['arguments']}))
    result = []
    for name, arguments in written:
        name, arguments = for_host(name, arguments, tools)
        result.append({'name': name, 'arguments': json.dumps(arguments, ensure_ascii=False)})
    return {'text': rest, 'calls': result}
