"""DispatchOutcome names only the tools that worked, so a failure is no lookup (ADR-0024)."""
from pathlib import Path
import sys
import unittest
from unittest.mock import AsyncMock

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / 'upstream' / 'DeepTutor')]
from deeptutor.runtime.agentic.tool_dispatch import _collect_outcome  # noqa: E402


class FailedCalls(unittest.IsolatedAsyncioTestCase):
    async def test_only_successful_calls_are_listed(self):
        outcome = await _collect_outcome(
            prepared=[('ok', 'read_source', {}), ('bad', 'web_fetch', {})],
            results=[{'result_text': 'text', 'success': True}, {'result_text': 'failed', 'success': False}],
            per_tool_trace_meta=[{}, {}], stream=AsyncMock(), source='chat', stage='executing')
        self.assertEqual(outcome.succeeded_tools, ('read_source',))


if __name__ == '__main__':
    unittest.main()
