"""File paths of 260 characters and more on an ordinary Windows computer.

The switch that allows them (``LongPathsEnabled``) is off there and on on GitHub's computers.
The Windows part of these tests therefore turns it off for one Python program, as long as
that program runs, and only on a computer that GitHub throws away afterwards.
"""
from __future__ import annotations

import ctypes
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "upstream" / "DeepTutor"), str(ROOT)]

START = ROOT / "scripts" / "sitecustomize.py"
SWITCH = r"SYSTEM\CurrentControlSet\Control\FileSystem", "LongPathsEnabled"
# Where the files of one answer go below the folder of the program, on the person's computer.
TURN = Path(
    "data", "deeptutor", "outputs", ".deeptutor", "chat", "2e1f7a59cda65ffb9355b8afa9e999f9",
    "workspaces", "ws_270fa4f1ffff5cfd938eb090972a208c", "outputs", "deep_question",
    "unified_1798049627218_d1ba502e", "turn_1798049627230_04fbdfa27f",
)

CHILD = r"""
import json, os, shutil, sys
from pathlib import Path
import sitecustomize
from deeptutor.services.search import _save_results
from deeptutor.services.workspace.execution import prepare_workspace_execution_env
from deeptutor.tools.question.question_extractor import save_questions_json

folder = sys.argv[1]

def web_search():
    kept = _save_results({"answer": "酶"}, os.path.join(folder, "web_search"), "duckduckgo")
    assert json.loads(Path(kept).read_text("utf-8")) == {"answer": "酶"}

def exam_paper():
    kept = save_questions_json([{"question_text": "酶"}], Path(folder) / "question_generation", "paper")
    assert "酶" in Path(kept).read_text("utf-8")

def programs_of_the_model():
    for place in prepare_workspace_execution_env(folder).values():
        assert not place.startswith(folder) or len(place) < 250 or os.path.isdir(os.path.dirname(place))

def files():
    inner = os.path.join(folder, "a folder of the learner", "and one more")
    os.makedirs(inner, exist_ok=True)
    first, second = (os.path.join(inner, name) for name in ("one.txt", "two.txt"))
    with open(first, "w", encoding="utf-8") as out:
        out.write("酶")
    os.replace(first, second)
    shutil.copyfile(second, first)
    assert sorted(os.listdir(inner)) == ["one.txt", "two.txt"]
    assert os.path.realpath(second) == second, os.path.realpath(second)

def outcome():
    said = {}
    for work in (web_search, exam_paper, programs_of_the_model, files):
        try:
            work()
            said[work.__name__] = "works"
        except OSError as exc:
            said[work.__name__] = type(exc).__name__
    return said

sys.stdout, shown = sys.stderr, sys.stdout
seen = {"file": sitecustomize.__file__, "folder": len(folder), "started": outcome()}
shutil.rmtree("\\\\?\\" + folder, ignore_errors=True)
os.makedirs(folder)
sitecustomize.allow_long_paths(False)
seen["without"] = outcome()
sitecustomize.allow_long_paths()
seen["again"] = outcome()
shown.write(json.dumps(seen))
"""


def _module():
    spec = importlib.util.spec_from_file_location("deepsteam_sitecustomize", START)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _windows(build: int) -> SimpleNamespace:
    return SimpleNamespace(platform="win32", getwindowsversion=lambda: SimpleNamespace(build=build))


class TheStartOfEveryPython(unittest.TestCase):
    def test_only_the_one_bit_is_changed(self):
        module, flags = _module(), ctypes.c_ubyte(0x04)
        with patch.object(module, "sys", _windows(19045)), patch.object(module, "_flags", lambda: flags):
            self.assertTrue(module.allow_long_paths())
            self.assertEqual(flags.value, 0x84)
            self.assertTrue(module.allow_long_paths(False))
            self.assertEqual(flags.value, 0x04)

    def test_other_systems_and_old_windows_are_left_alone(self):
        module = _module()

        def touched():
            raise AssertionError("the memory of the process was touched")

        with patch.object(module, "_flags", touched):
            for system in (SimpleNamespace(platform="linux"), _windows(14393)):
                with self.subTest(system.platform), patch.object(module, "sys", system):
                    self.assertFalse(module.allow_long_paths())

    def test_a_program_starts_also_where_the_bit_cannot_be_set(self):
        source = START.read_text(encoding="utf-8")
        names = {"sys": _windows(19045)}

        def importing(name, *rest):
            if name in names:
                return names[name]
            raise ImportError(name)

        space = {"__builtins__": {**vars(__import__("builtins")), "__import__": importing}, "__name__": "start"}
        exec(compile(source, str(START), "exec"), space)  # noqa: S102 - the file under test
        with self.assertRaises(ImportError):
            space["allow_long_paths"]()

    def test_the_shipped_python_loads_it_by_itself(self):
        build = (ROOT / ".github" / "ci" / "windows_build.py").read_text(encoding="utf-8")
        search_path = build.split("'python313._pth').write_text(", 1)[1].split("encoding=", 1)[0]
        self.assertIn(r"..\\..\\scripts\n", search_path)
        self.assertIn("import site", search_path)
        packed = (ROOT / "installer" / "build_installer.py").read_text(encoding="utf-8")
        self.assertIn("for directory in ('portal', 'integration', 'scripts', 'demo'):", packed)
        if Path(sys.executable).parent == ROOT / "runtime" / "python":
            self.assertEqual(Path(sys.modules["sitecustomize"].__file__).resolve(), START)


class ASearchWhoseCopyCannotBeKept(unittest.TestCase):
    def test_what_was_found_still_answers(self):
        from deeptutor.services import search

        found = SimpleNamespace(
            metadata={}, to_dict=lambda: {"answer": "Km 是半最大速度时的底物浓度。", "citations": []}
        )
        provider = SimpleNamespace(
            name="duckduckgo", supports_answer=True, search=lambda *args, **kwargs: found
        )
        with tempfile.TemporaryDirectory() as folder:
            taken = Path(folder) / "web_search"
            taken.write_text("a file where the folder should be", encoding="utf-8")
            with (
                patch.object(search, "_get_web_search_config", return_value={"enabled": True}),
                patch.object(search, "get_provider", return_value=provider),
                patch.object(search, "filter_web_search_response", lambda response, **settings: response),
                self.assertLogs(search._logger, "WARNING") as told,
            ):
                result = search.web_search("Km", output_dir=str(taken), provider="duckduckgo")
        self.assertEqual(result["answer"], "Km 是半最大速度时的底物浓度。")
        self.assertNotIn("result_file", result)
        self.assertIn("could not be kept", "".join(told.output))


@unittest.skipUnless(sys.platform == "win32", "Windows only")
class AComputerWithTheSwitchOff(unittest.TestCase):
    def _switch(self) -> int:
        import winreg

        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, SWITCH[0]) as key:
            try:
                return winreg.QueryValueEx(key, SWITCH[1])[0]
            except FileNotFoundError:
                return 0

    def _turn_off(self) -> None:
        import winreg

        def write(value: int) -> None:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, SWITCH[0], 0, winreg.KEY_SET_VALUE) as key:
                winreg.SetValueEx(key, SWITCH[1], 0, winreg.REG_DWORD, value)

        self.addCleanup(write, self._switch())
        write(0)

    def test_long_paths_work_and_would_not_without_it(self):
        base = Path(tempfile.mkdtemp(prefix="ds-"))
        thrown_away = os.environ.get("GITHUB_ACTIONS") == "true"
        if thrown_away:
            base.rmdir()
            # As long as the folder of the program on the person's computer.
            base = Path("D:\\", "DeepSteam-" + base.name[-5:])
            base.mkdir()
        self.addCleanup(shutil.rmtree, "\\\\?\\" + str(base), True)
        folder = Path(os.path.realpath(base)) / TURN
        if thrown_away:
            self._turn_off()
            self.assertEqual(self._switch(), 0)
            # Any other Python: the same manifest, without our file.
            folder.mkdir(parents=True)
            write = "import sys; open(sys.argv[1], 'w').close()"
            for name, outcome in (("a" * 20, ""), ("a" * 60, "FileNotFoundError")):
                run = subprocess.run(
                    [shutil.which("python"), "-I", "-c", write, str(folder / name)],
                    capture_output=True, text=True, timeout=60,
                )
                self.assertIn(outcome, run.stderr)
                self.assertEqual(bool(run.returncode), bool(outcome), run.stderr)
        environment = {key: value for key, value in os.environ.items() if not key.startswith("PYTHON")}
        run = subprocess.run(
            [sys.executable, "-I", "-B", "-X", "utf8", "-c", CHILD, str(folder)],
            capture_output=True, text=True, encoding="utf-8", env=environment, timeout=100,
        )
        self.assertEqual(run.returncode, 0, run.stderr)
        seen = json.loads(run.stdout)
        self.assertEqual(Path(seen["file"]).resolve(), START)
        self.assertEqual(set(seen["started"].values()), {"works"})
        self.assertEqual(set(seen["without"].values()), {"FileNotFoundError"})
        self.assertEqual(set(seen["again"].values()), {"works"})


if __name__ == "__main__":
    unittest.main()
