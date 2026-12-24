"""File paths of 260 characters and more on an ordinary Windows computer.

The switch that allows them (``LongPathsEnabled``) is off there and on on GitHub's computers.
The Windows part of these tests therefore turns it off for one Python program, as long as
that program runs, and only on a computer that GitHub throws away afterwards.
"""
from __future__ import annotations

import builtins
import ctypes
import io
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
import wave

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "upstream" / "DeepTutor"), str(ROOT)]

START = ROOT / "scripts" / "sitecustomize.py"
SWITCH = r"SYSTEM\CurrentControlSet\Control\FileSystem", "LongPathsEnabled"
THROWN_AWAY = os.environ.get("GITHUB_ACTIONS") == "true"
# The folder that the setup chooses by itself on a computer without a second drive.
WITHOUT_D = r"C:\Users\Administrator\AppData\Local\Programs\DeepSteam"
# Where the files of one quiz go below the folder of the program.
TURN = Path(
    "data", "deeptutor", "outputs", ".deeptutor", "chat", "2e1f7a59cda65ffb9355b8afa9e999f9",
    "workspaces", "ws_270fa4f1ffff5cfd938eb090972a208c", "outputs", "deep_question",
    "unified_1798049627218_d1ba502e", "turn_1798049627230_04fbdfa27f",
)

CHILD = r"""
import json, os, shutil, subprocess, sys
from pathlib import Path
import sitecustomize
from deeptutor.agents.research.checkpoint import ResearchCheckpoint
from deeptutor.agents.research.utils.citation_manager import CitationManager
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

def report():
    findings = CitationManager("report", ResearchCheckpoint(Path(folder).parent, {}).folder)
    findings._save_citations()
    assert findings.citations_file.is_file()

def programs_of_the_model():
    answer = folder.replace("deep_question", "chat")
    os.makedirs(answer, exist_ok=True)
    for place in prepare_workspace_execution_env(answer).values():
        assert not place.startswith(answer) or os.path.isdir(os.path.dirname(place)), place
    write = "import os; open(os.path.join(os.getcwd(), 'a file of the model.txt'), 'w').close()"
    subprocess.run([sys.executable, "-I", "-c", write], cwd=answer, check=True, timeout=30)
    assert os.path.isfile(os.path.join(answer, "a file of the model.txt"))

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
    for work in (web_search, exam_paper, report, programs_of_the_model, files):
        try:
            work()
            said[work.__name__] = "works"
        except OSError as exc:
            said[work.__name__] = type(exc).__name__
    return said

sys.stdout, shown = sys.stderr, sys.stdout
seen = {"file": sitecustomize.__file__, "started": outcome()}
shutil.rmtree("\\\\?\\" + str(Path(folder).parents[2]), ignore_errors=True)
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
        with (
            patch.object(module, "sys", _windows(19045)),
            patch.object(module, "_flags", lambda: flags),
        ):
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

        basics = {**vars(builtins), "__import__": importing}
        space = {"__builtins__": basics, "__name__": "start"}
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


class TheSoundOfAnOverview(unittest.TestCase):
    def test_ffmpeg_does_not_have_to_open_the_folder_of_the_answer(self):
        from deeptutor.capabilities.audio_overview import pipeline

        with tempfile.TemporaryDirectory() as folder:
            kept = Path(folder) / "outputs"
            kept.mkdir()

            def ffmpeg(argv, **options):
                self.assertFalse([part for part in argv if part.startswith(str(kept))], argv)
                if argv[-1] != "pipe:1":
                    Path(argv[-1]).write_bytes(b"mp3 of " + Path(argv[argv.index("-i") + 1]).read_bytes())
                return SimpleNamespace(returncode=0, stdout=options.get("input", b""))

            with patch.object(pipeline.subprocess, "run", ffmpeg):
                sound = pipeline._render_audio(
                    [(b"one ", "audio/mpeg"), (b"two", "audio/mpeg")], kept, "audio-overview"
                )
            self.assertEqual(sound, kept / "audio-overview.mp3")
            self.assertEqual(sound.read_bytes(), b"mp3 of one two")

    def test_parts_that_need_no_ffmpeg_are_joined_as_before(self):
        from deeptutor.capabilities.audio_overview import pipeline

        part = io.BytesIO()
        with wave.open(part, "wb") as out:
            out.setnchannels(1)
            out.setsampwidth(2)
            out.setframerate(24000)
            out.writeframes(b"\0\1" * 10)
        with tempfile.TemporaryDirectory() as folder:
            sound = pipeline._render_audio(
                [(part.getvalue(), "audio/wav")] * 2, Path(folder), "audio-overview"
            )
            with wave.open(str(sound), "rb") as joined:
                self.assertEqual(joined.getnframes(), 20)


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

    def _answer(self, program: str) -> Path:
        """The folder of one answer, as long as below this folder of the program."""
        base = Path(tempfile.mkdtemp(prefix="ds-"))
        if THROWN_AWAY:
            base.rmdir()
            base = Path("D:\\", ("ds-" + base.name[-5:]).ljust(len(program) - 3, "x"))
            base.mkdir()
            self.assertEqual(len(str(base)), len(program))
        self.addCleanup(shutil.rmtree, "\\\\?\\" + str(base), True)
        return Path(os.path.realpath(base)) / TURN

    def _outcomes(self, folder: Path) -> dict:
        environment = {key: value for key, value in os.environ.items() if not key.startswith("PYTHON")}
        run = subprocess.run(
            [sys.executable, "-I", "-B", "-X", "utf8", "-c", CHILD, str(folder)],
            capture_output=True, text=True, encoding="utf-8", env=environment, timeout=100,
        )
        self.assertEqual(run.returncode, 0, run.stderr)
        seen = json.loads(run.stdout)
        self.assertEqual(Path(seen["file"]).resolve(), START)
        self.assertEqual(set(seen["started"].values()), {"works"}, seen)
        self.assertEqual(set(seen["again"].values()), {"works"}, seen)
        return seen["without"]

    def test_any_other_python_cannot_keep_a_file_with_a_long_name(self):
        if not THROWN_AWAY:
            self.skipTest("changes the registry of the computer")
        folder = self._answer(r"D:\DeepSteam")
        self._turn_off()
        self.assertEqual(self._switch(), 0)
        folder.mkdir(parents=True)
        write = "import sys; open(sys.argv[1], 'w').close()"
        for name, outcome in (("a" * 20, ""), ("a" * 60, "FileNotFoundError")):
            run = subprocess.run(
                [shutil.which("python"), "-I", "-c", write, str(folder / name)],
                capture_output=True, text=True, timeout=60,
            )
            self.assertIn(outcome, run.stderr)
            self.assertEqual(bool(run.returncode), bool(outcome), run.stderr)

    def test_what_is_found_and_read_can_be_kept(self):
        if THROWN_AWAY:
            self._turn_off()
        without = self._outcomes(self._answer(r"D:\DeepSteam"))
        for work in ("web_search", "exam_paper", "files"):
            self.assertEqual(without[work], "FileNotFoundError", without)

    def test_a_quiz_and_a_report_begin_where_there_is_no_second_drive(self):
        if THROWN_AWAY:
            self._turn_off()
        without = self._outcomes(self._answer(WITHOUT_D))
        self.assertEqual(set(without.values()), {"FileNotFoundError"}, without)


if __name__ == "__main__":
    unittest.main()
