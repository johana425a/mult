"""DeepSteam starts in a folder that is named with characters the computer's code page lacks.

What a program prints for another one is written in that code page. On an English Windows it
has no Chinese characters, and the installation ended while it printed the name of its folder.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
START = ROOT / "scripts" / "sitecustomize.py"
REPAIR = ROOT / "installer" / "repair_install_paths.py"
NAME = "学习 软件 ☕"

PRINTS = """
import json, runpy, sys
sys.stdout.reconfigure(errors="surrogateescape")  # as on Windows, whatever starts this test
if sys.argv[2] == "now":
    runpy.run_path(sys.argv[1])
print(json.dumps({"folder": sys.argv[3]}, ensure_ascii=False))
"""


class AFolderNamedInAnyScript(unittest.TestCase):
    def _print(self, how: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            [sys.executable, "-c", PRINTS, str(START), how, NAME],
            env={**os.environ, "PYTHONUTF8": "0", "PYTHONIOENCODING": "cp1252"},
            capture_output=True,
            timeout=60,
        )

    def test_a_program_prints_what_the_code_page_lacks(self):
        done = self._print("now")
        self.assertEqual(done.returncode, 0, done.stderr.decode("ascii", "replace"))
        self.assertEqual(json.loads(done.stdout.decode("ascii")), {"folder": NAME})

    def test_it_ended_there_before(self):
        done = self._print("before")
        self.assertEqual(done.returncode, 1)
        self.assertIn(b"UnicodeEncodeError", done.stderr)

    @unittest.skipUnless(sys.platform == "win32", "the links between the folders are made on Windows only")
    def test_the_first_step_of_every_start(self):
        folder = Path(tempfile.mkdtemp()) / NAME
        self.addCleanup(shutil.rmtree, folder.parent, True)
        (folder / "installer").mkdir(parents=True)
        (folder / "packages" / "one").mkdir(parents=True)
        (folder / "packages" / "one" / "file.txt").write_text("读得到", encoding="utf-8")
        (folder / "installer" / "junctions.json").write_text(
            json.dumps([{"path": "links/one", "target": "packages/one"}]), encoding="utf-8"
        )
        # Started like the setup and Start-DeepSteam.ps1 start it.
        done = subprocess.run(
            [sys.executable, "-I", "-B", str(REPAIR), str(folder)], capture_output=True, timeout=60
        )
        self.assertEqual(done.returncode, 0, done.stderr.decode("ascii", "replace"))
        self.assertEqual(json.loads(done.stdout.decode("ascii"))["repaired"], 1)
        self.assertEqual((folder / "links" / "one" / "file.txt").read_text(encoding="utf-8"), "读得到")


if __name__ == "__main__":
    unittest.main()
