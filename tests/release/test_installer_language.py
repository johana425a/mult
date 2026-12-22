"""Compile the installer with its language tests and check every display language.

Uses the .NET Framework compiler on Windows, or Mono's mcs where it is installed.
Nothing is installed, shown or registered.
"""
from pathlib import Path
import os
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
CSC = Path('C:/Windows/Microsoft.NET/Framework64/v4.0.30319/csc.exe')
REFERENCES = ['System.Windows.Forms.dll', 'System.Drawing.dll', 'System.Runtime.Serialization.dll',
              'System.IO.Compression.dll', 'System.IO.Compression.FileSystem.dll']
SOURCES = [ROOT / 'installer/DeepSteamSetup.cs', ROOT / 'installer/SetupText.cs', ROOT / 'tests/release/InstallerLanguageTests.cs']


def compiler():
    if os.name == 'nt' and CSC.is_file():
        return [str(CSC), '/nologo', '/codepage:65001'], []
    mcs = shutil.which('mcs')
    if mcs and shutil.which('mono'):
        return [mcs, '-nologo', '-langversion:5', '-codepage:utf8'], ['mono']
    return None, None


class InstallerLanguageTests(unittest.TestCase):
    def test_every_language_is_complete_and_selectable(self):
        command, runner = compiler()
        if command is None:
            self.skipTest('No C# compiler: needs Windows .NET Framework or Mono')
        with tempfile.TemporaryDirectory(prefix='DeepSteam language fixture ') as temporary:
            exe = Path(temporary) / 'languages.exe'
            args = command + ['/target:exe', '/main:DeepSteamInstaller.InstallerLanguageTests', '/out:' + str(exe)]
            args += ['/reference:' + name for name in REFERENCES] + [str(path) for path in SOURCES]
            build = subprocess.run(args, capture_output=True, timeout=120)
            self.assertEqual(build.returncode, 0, build.stdout.decode('utf-8', 'replace') + build.stderr.decode('utf-8', 'replace'))
            result = subprocess.run(runner + [str(exe), str(ROOT / 'installer/DeepSteamSetup.cs')], capture_output=True, timeout=120)
            self.assertEqual(result.returncode, 0, result.stderr.decode('utf-8', 'replace'))
            print(result.stdout.decode('utf-8', 'replace').strip())


if __name__ == '__main__':
    unittest.main(verbosity=2)
