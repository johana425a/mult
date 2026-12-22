"""The mastery store survives SQLite removing its WAL while it is being checked."""

from __future__ import annotations

import errno
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from deeptutor.learning.storage import LearningStore


class MasteryStoreWalRaceTests(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        LearningStore(self.root)

    def _open_while_the_wal_goes_away(self, error: OSError) -> LearningStore:
        real_stat = Path.stat

        def stat(path: Path, **options):
            if path.name.endswith("-wal"):
                raise error
            return real_stat(path, **options)

        # The file is still there when its presence is asked for, and gone when
        # its time is read.
        with mock.patch.object(Path, "exists", lambda path: True), mock.patch.object(
            Path, "stat", stat
        ):
            return LearningStore(self.root)

    def test_a_wal_removed_during_the_check_does_not_fail_the_request(self) -> None:
        store = self._open_while_the_wal_goes_away(
            FileNotFoundError(errno.ENOENT, "No such file or directory")
        )
        self.assertEqual(store.list_all(), [])

    def test_a_wal_windows_is_still_removing_does_not_fail_the_request(self) -> None:
        store = self._open_while_the_wal_goes_away(PermissionError(errno.EACCES, "Access is denied"))
        self.assertEqual(store.list_all(), [])


if __name__ == "__main__":
    unittest.main()
