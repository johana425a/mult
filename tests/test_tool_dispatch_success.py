"""DispatchOutcome tells the tools that worked from those that failed (ADR-0024)."""
from pathlib import Path
import sys
import unittest
from unittest.mock import AsyncMock

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / 'upstream' / 'DeepTutor')]
from deeptutor.runtime.agentic.tool_dispatch import _collect_outcome  # noqa: E402


class FailedCalls(unittest.IsolatedAsyncioTestCase):
    async def test_each_call_is_listed_and_shown_as_what_it_was(self):
        stream = AsyncMock()
        outcome = await _collect_outcome(
            prepared=[('ok', 'read_source', {}), ('bad', 'web_fetch', {})],
            results=[{'result_text': 'text', 'success': True}, {'result_text': 'failed', 'success': False}],
            per_tool_trace_meta=[{}, {}], stream=stream, source='chat', stage='executing')
        self.assertEqual(outcome.succeeded_tools, ('read_source',))
        self.assertEqual(outcome.failed_tools, ('web_fetch',))
        shown = [call.kwargs['metadata']['call_state'] for call in stream.tool_result.await_args_list]
        self.assertEqual(shown, ['complete', 'error'])


if __name__ == '__main__':
    unittest.main()
