"""The folder with the Harness's token and sessions belongs to the learner's account alone.

The program must be able to say which account that is, whatever its name is written with.
"""
from __future__ import annotations

import base64
import json
import os
from pathlib import Path
import secrets
import shutil
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "scripts"), str(ROOT)]
import harness_runtime

THROWN_AWAY = os.environ.get("GITHUB_ACTIONS") == "true"
NUMBER = "S-1-5-21-1004336348-1177238915-682003330-1001"

# What the program does at each start, run by another account.
AS_THE_LEARNER = r"""
import json, subprocess, sys, tempfile
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import harness_runtime
folder = Path(tempfile.mkdtemp(dir=sys.argv[2]))
name = subprocess.check_output(["whoami.exe"], text=True, errors="replace").strip()
by_name = subprocess.run(["icacls.exe", str(folder), "/grant:r", name + ":(OI)(CI)F"], capture_output=True).returncode
harness_runtime.private_directory(folder / "state")
(folder / "state" / "control-token").write_text("kept", encoding="utf-8")
rights = subprocess.run(["icacls.exe", str(folder / "state")], capture_output=True).stdout
Path(sys.argv[3]).write_text(json.dumps({"name": name, "by_name": by_name, "rights": rights.count(b"(OI)(CI)(F)"),
                                         "entries": rights.count(b":(")}), encoding="utf-8")
"""


class TheAccountOfTheLearner(unittest.TestCase):
    def test_it_is_named_by_its_number(self):
        for said in (
            b'"desktop-1\\jos\x82 m\x81ller","%s"\r\n' % NUMBER.encode(),  # a console of Western Europe
            b'"desktop-1\\\xd5\xc5\xc8\xfd","%s"\r\n' % NUMBER.encode(),  # a Chinese one
            b'"desktop-1\\s-1-5-18","%s"\r\n' % NUMBER.encode(),
        ):
            asked = []

            def run(argv, **options):
                asked.append(argv)
                return SimpleNamespace(returncode=0)

            with (
                self.subTest(said),
                tempfile.TemporaryDirectory() as folder,
                patch.object(harness_runtime, "os", SimpleNamespace(name="nt")),
                patch.object(harness_runtime.subprocess, "check_output", return_value=said),
                patch.object(harness_runtime.subprocess, "run", run),
            ):
                harness_runtime.private_directory(Path(folder))
                self.assertEqual(
                    asked, [["icacls.exe", folder, "/inheritance:r", "/grant:r", f"*{NUMBER}:(OI)(CI)F"]]
                )

    def test_without_an_account_nothing_is_opened_to_others(self):
        with (
            tempfile.TemporaryDirectory() as folder,
            patch.object(harness_runtime, "os", SimpleNamespace(name="nt")),
            patch.object(harness_runtime.subprocess, "check_output", return_value=b"ERROR\r\n"),
            patch.object(harness_runtime.subprocess, "run", side_effect=AssertionError("rights were changed")),
            self.assertRaises(RuntimeError),
        ):
            harness_runtime.private_directory(Path(folder))


@unittest.skipUnless(sys.platform == "win32" and THROWN_AWAY, "makes an account on a computer that is thrown away")
class AnAccountWithAnAccent(unittest.TestCase):
    NAME = "José Müller"

    def _powershell(self, script: str, **values: str) -> subprocess.CompletedProcess:
        whole = "$ErrorActionPreference = 'Stop'; $ProgressPreference = 'SilentlyContinue'\n" + script
        # The newer PowerShell, in which the tests may have been started, names its own modules there.
        around = {name: value for name, value in os.environ.items() if name.upper() != "PSMODULEPATH"}
        return subprocess.run(
            ["powershell.exe", "-NoLogo", "-NoProfile", "-NonInteractive", "-EncodedCommand",
             base64.b64encode(whole.encode("utf-16-le")).decode("ascii")],
            capture_output=True, env={**around, **values}, timeout=100,
        )

    def test_the_folder_is_protected_for_it_too(self):
        work = Path(tempfile.mkdtemp(prefix="ds-", dir="D:\\"))
        self.addCleanup(shutil.rmtree, work, True)
        script, answer = work / "learner.py", work / "answer.json"
        script.write_text(AS_THE_LEARNER, encoding="utf-8")
        password = "Aa1!" + secrets.token_urlsafe(16)
        self.addCleanup(self._powershell, f"Remove-LocalUser -Name '{self.NAME}'")
        done = self._powershell(
            f"""
            $secret = ConvertTo-SecureString $env:LEARNER_SECRET -AsPlainText -Force
            New-LocalUser -Name '{self.NAME}' -Password $secret | Out-Null
            & icacls.exe $env:LEARNER_WORK /grant '*S-1-5-32-545:(OI)(CI)F' | Out-Null
            $who = New-Object System.Management.Automation.PSCredential('{self.NAME}', $secret)
            $run = Start-Process -FilePath $env:LEARNER_PYTHON -Credential $who -LoadUserProfile -WorkingDirectory $env:LEARNER_WORK `
                -ArgumentList $env:LEARNER_LINE -RedirectStandardError (Join-Path $env:LEARNER_WORK 'error.txt') -PassThru -Wait
            exit $run.ExitCode
            """,
            LEARNER_SECRET=password, LEARNER_WORK=str(work), LEARNER_PYTHON=sys.executable,
            LEARNER_LINE=subprocess.list2cmdline(
                ["-I", "-B", str(script), str(ROOT / "scripts"), str(work), str(answer)]
            ),
        )
        error = work / "error.txt"
        told = done.stderr.decode("utf-8", "replace")[-1500:]
        if error.exists():
            told += error.read_text("utf-8", "replace")[-2500:]
        self.assertTrue(answer.is_file(), f"exit {done.returncode}: {told}")
        seen = json.loads(answer.read_text(encoding="utf-8"))
        print(seen)
        self.assertNotEqual(seen["by_name"], 0, seen)
        self.assertEqual((seen["rights"], seen["entries"]), (1, 1), seen)


if __name__ == "__main__":
    unittest.main()
