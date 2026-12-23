"""A value that a model wrote as text gets the type that the tool declares.

``bool("false")`` is true. An explanation that had failed was once recorded as
passed because of that; the same fault was in every other tool with a switch.
"""
import json
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / 'upstream' / 'DeepTutor')]
from deeptutor.core.tool_protocol import BaseTool, ToolDefinition, ToolParameter, ToolResult  # noqa: E402
from deeptutor.runtime.agentic.tool_arg_guard import as_declared  # noqa: E402
from deeptutor.runtime.agentic.tool_dispatch import dispatch_tool_calls  # noqa: E402
from deeptutor.runtime.registry.tool_registry import ToolRegistry  # noqa: E402


class Switches(BaseTool):
    """A tool that keeps what it was called with."""

    def __init__(self):
        self.calls = []

    def get_definition(self):
        kinds = {'on': 'boolean', 'count': 'integer', 'share': 'number', 'rows': 'array', 'about': 'object', 'text': 'string'}
        return ToolDefinition(name='switches', description='', parameters=[
            ToolParameter(name=name, type=kind, required=False) for name, kind in kinds.items()])

    async def execute(self, **kwargs):
        kwargs.pop('event_sink', None)
        self.calls.append(kwargs)
        return ToolResult(content='done')


def declared(**args):
    return as_declared(Switches().get_definition(), args)


class ValuesAsText(unittest.TestCase):
    def test_a_switch_that_is_written_as_a_word_is_not_always_on(self):
        for word, value in (('false', False), ('False', False), (' no ', False), ('0', False),
                            ('true', True), ('YES', True), ('1', True)):
            with self.subTest(word):
                self.assertIs(declared(on=word)['on'], value)

    def test_numbers_and_lists_are_read_too(self):
        self.assertEqual(declared(count='3', share='0.5', rows='["a", "b"]', about='{"a": 1}'),
                         {'count': 3, 'share': 0.5, 'rows': ['a', 'b'], 'about': {'a': 1}})
        self.assertIsInstance(declared(count='3.0')['count'], int)
        # The text of a formula survives the second reading.
        self.assertEqual(declared(rows=r'["$\frac{1}{2}$ and \theta"]')['rows'], [r'$\frac{1}{2}$ and \theta'])

    def test_what_does_not_read_as_the_type_is_left_to_the_tool(self):
        args = {'on': 'maybe', 'count': '3.5', 'share': 'nan', 'rows': 'first, second', 'about': '[1]', 'text': 'false', 'other': '1'}
        self.assertEqual(declared(**args), args)
        typed = {'on': False, 'count': 3, 'share': 1, 'rows': [], 'about': {}, 'text': '3'}
        self.assertEqual(declared(**typed), typed)

    def test_a_schema_from_a_plugin_is_read_the_same_way(self):
        definition = ToolDefinition(name='plugin', description='', raw_parameters={'properties': {
            'dry_run': {'type': 'boolean'}, 'either': {'type': ['string', 'null']}, 'any': {}}})
        self.assertEqual(as_declared(definition, {'dry_run': 'false', 'either': 'false', 'any': 'false'}),
                         {'dry_run': False, 'either': 'false', 'any': 'false'})
        bare = ToolDefinition(name='plugin', description='', raw_parameters={})
        self.assertEqual(as_declared(bare, {'dry_run': 'false'}), {'dry_run': 'false'})

    def test_every_switch_of_the_built_in_tools_can_be_turned_off(self):
        registry = ToolRegistry()
        registry.load_builtins()
        switches = [(definition, row.name) for definition in registry.get_definitions()
                    for row in definition.parameters if row.type == 'boolean']
        self.assertGreater(len(switches), 3)
        for definition, name in switches:
            with self.subTest(tool=definition.name, switch=name):
                self.assertIs(as_declared(definition, {name: 'false'})[name], False)


class ThroughTheDispatcher(unittest.IsolatedAsyncioTestCase):
    async def test_the_tool_receives_the_typed_value(self):
        tool = Switches()
        registry = ToolRegistry()
        registry.register(tool)
        context = SimpleNamespace(session_id='s1', metadata={}, extension=lambda name: {})
        await dispatch_tool_calls(
            tool_calls=[{'id': 'call-1', 'name': 'switches', 'arguments': json.dumps({'on': 'false', 'count': '2'})}],
            context=context, stream=AsyncMock(), registry=registry, iteration_index=0, stage='executing', source='chat')
        self.assertEqual(tool.calls, [{'on': False, 'count': 2}])


if __name__ == '__main__':
    unittest.main()
