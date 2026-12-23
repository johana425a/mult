"""A virus scanner, a search index or a backup has a new file open for a moment.

Windows refuses to move, replace or delete it during that time. Every Python program of
DeepSteam tries again, and does not wait where that cannot help.
"""
from __future__ import annotations

import asyncio
import importlib
import importlib.util
import os
from pathlib import Path
import shutil
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "upstream" / "DeepTutor")]
START = ROOT / "scripts" / "sitecustomize.py"
CHANGED = ("unlink", "remove", "rmdir", "replace", "rename")


def _module():
    spec = importlib.util.spec_from_file_location("deepsteam_sitecustomize", START)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _refusal(number: int, path) -> PermissionError:
    error = PermissionError(13, "The process cannot access the file", str(path))
    error.winerror = number
    return error


class AsOnWindows(unittest.TestCase):
    """The same on every system: calls of the system that refuse as often as a test says."""

    def setUp(self) -> None:
        # Everything is as before when the test has ended.
        before = patch.multiple(os, **{name: getattr(os, name) for name in CHANGED})
        before.start()
        self.addCleanup(before.stop)
        system = importlib.import_module(os.name)
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.refusals: list[int] = []
        self.asked = 0
        self.waited: list[float] = []

        def refusing(name):
            really = getattr(system, name)

            def call(path, *more, **options):
                self.asked += 1
                if self.refusals:
                    raise _refusal(self.refusals.pop(0), path)
                return really(path, *more, **options)

            return call

        clock = patch.object(time, "sleep", self.waited.append)
        clock.start()
        self.addCleanup(clock.stop)
        # On Windows the module changes these calls as soon as it is loaded.
        module = _module()
        for name in CHANGED:
            setattr(os, name, refusing(name))
        with patch.object(module, "sys", SimpleNamespace(platform="win32")):
            module.wait_for_other_programs()

    def test_a_file_that_is_let_go_is_moved_replaced_and_deleted(self):
        new, target = self.folder / "new.tmp", self.folder / "kept.json"
        target.write_text("old")
        new.write_text("new")
        self.refusals = [32, 32, 5]
        new.replace(target)
        self.assertEqual(target.read_text(), "new")
        self.assertEqual((self.asked, self.waited), (4, [0.05, 0.1, 0.2]))

        self.refusals = [5]
        os.rename(target, new)
        self.refusals = [32]
        os.unlink(new)
        self.assertEqual(list(self.folder.iterdir()), [])

    def test_a_folder_with_a_new_file_is_deleted(self):
        inner = self.folder / "inner"
        inner.mkdir()
        (inner / "page.txt").write_text("酶")
        self.refusals = [32]
        shutil.rmtree(inner)
        self.assertFalse(inner.exists())

    def test_a_file_that_stays_open_is_named_and_waited_for_once(self):
        first, second = self.folder / "a", self.folder / "b"
        for path in (first, second):
            path.write_text("x")
        self.refusals = [32] * 6
        with self.assertRaises(PermissionError) as refused:
            os.unlink(first)
        self.assertEqual(refused.exception.winerror, 32)
        self.assertLess(sum(self.waited), 1.5)
        self.waited.clear()

        self.refusals = [32]
        with self.assertRaises(PermissionError):
            os.unlink(second)
        self.assertEqual(self.waited, [])

        # Another folder has nothing to do with it.
        elsewhere = self.folder / "elsewhere"
        elsewhere.mkdir()
        (elsewhere / "c").write_text("x")
        self.refusals = [32]
        os.unlink(elsewhere / "c")
        self.assertEqual(self.waited, [0.05])

    def test_what_waiting_cannot_change_is_refused_at_once(self):
        path = self.folder / "read-only"
        path.write_text("x")
        self.refusals = [5]
        with self.assertRaises(PermissionError):
            os.remove(path)
        with self.assertRaises(FileNotFoundError):
            os.unlink(self.folder / "missing")
        with self.assertRaises(OSError):
            os.rmdir(self.folder)  # It holds the file.
        self.assertEqual(self.waited, [])


class OnThisSystem(unittest.TestCase):
    @unittest.skipIf(sys.platform == "win32", "Windows has such files")
    def test_other_systems_are_left_alone(self):
        before = [getattr(os, name) for name in CHANGED]
        _module().wait_for_other_programs()
        self.assertEqual([getattr(os, name) for name in CHANGED], before)

    @unittest.skipUnless(sys.platform == "win32", "Only Windows refuses it")
    def test_windows_itself(self):
        # Imported by the packaged Python before anything else. Another one gets it here.
        if os.replace.__module__ != "os":
            before = patch.multiple(os, **{name: getattr(os, name) for name in CHANGED})
            before.start()
            self.addCleanup(before.stop)
            _module().wait_for_other_programs()
        with tempfile.TemporaryDirectory() as name:
            folder = Path(name) / "资料"
            folder.mkdir()
            kept, new = folder / "kept.json", folder / "new.tmp"

            def while_scanned(path: Path, action) -> None:
                """Do *action* while another thread has *path* open for a moment."""
                opened = threading.Event()

                def scan():
                    with path.open("rb"):
                        opened.set()
                        time.sleep(0.3)

                scanner = threading.Thread(target=scan)
                scanner.start()
                self.addCleanup(scanner.join)
                self.assertTrue(opened.wait(30))
                action()
                scanner.join()

            for scanned in (kept, new):  # The one that is replaced, and the one that is moved.
                kept.write_text("old")
                new.write_text("new")
                while_scanned(scanned, lambda: new.replace(kept))
                self.assertEqual(kept.read_text(), "new")
            while_scanned(kept, lambda: folder.rename(folder.with_name("moved")))
            kept = folder.with_name("moved") / "kept.json"
            while_scanned(kept, kept.unlink)
            self.assertFalse(kept.exists())

            kept.write_text("still open")
            with kept.open("rb"), patch.object(time, "sleep", wraps=time.sleep) as waited:
                for pauses in (5, 0):
                    with self.assertRaises(PermissionError):
                        kept.unlink()
                    self.assertEqual(waited.call_count, pauses)
                    waited.reset_mock()


class WhileStarting(unittest.TestCase):
    """The start asks the portal twice a second whether everything runs, and gives it 3 seconds.

    Each time a database is opened and closed, Windows creates and deletes two files beside it.
    SQLite waits for them as well, so three databases in one answer took more than 5 seconds."""

    def test_the_portal_answers_with_one_look_at_its_records(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            with patch.dict(os.environ, {"EDUAGENT_DATA": folder}):
                portal = importlib.import_module("portal.app")
            store = importlib.import_module("portal.storage").Store(Path(folder) / "records")
            for name in ("one", "two"):
                store.insert("materials", {"id": name, "text": "a whole book", "created_at": name})
            store.insert("lessons", {"id": "lesson", "created_at": "x"})
            with (
                patch.object(portal, "store", store),
                patch.object(portal, "healthy", AsyncMock(return_value=True)),
                patch.object(store, "connect", wraps=store.connect) as opened,
            ):
                answer = asyncio.run(portal.status())
            self.assertEqual(answer["counts"], {"materials": 2, "lessons": 1, "attempts": 0})
            self.assertEqual(opened.call_count, 1)


if __name__ == "__main__":
    unittest.main()
