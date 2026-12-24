"""The library of books, goals and readings shows what was used last first (ADR 0069)."""
from __future__ import annotations

import asyncio
from pathlib import Path
import sys
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'upstream' / 'DeepTutor'))

from deeptutor.api.routers import dashboard  # noqa: E402
from deeptutor.services.workspace import navigation  # noqa: E402


class OneListForAllWorkspaces(unittest.TestCase):
    def test_a_new_book_is_not_below_the_old_ones_of_another_workspace(self):
        rows = [
            {'id': 'read yesterday', 'updated_at': 20.0, 'content_workspace_id': ''},
            {'id': 'never touched', 'content_workspace_id': ''},
            {'id': 'just written', 'updated_at': 30.0, 'content_workspace_id': 'ws_1'},
        ]
        with mock.patch.object(
            navigation, 'read_workspace_indexes', mock.AsyncMock(return_value=(rows, []))
        ):
            result = asyncio.run(dashboard.get_learning_library('books'))
        self.assertEqual(
            [row['id'] for row in result['items']],
            ['just written', 'read yesterday', 'never touched'],
        )


if __name__ == '__main__':
    unittest.main()
