"""Compile the shipping installer and check where it installs next to an older DeepSteam."""
from pathlib import Path
import os
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
CSC = Path('C:/Windows/Microsoft.NET/Framework64/v4.0.30319/csc.exe')


@unittest.skipUnless(os.name == 'nt' and CSC.is_file(), 'needs the Windows .NET Framework compiler')
class InstallerUpgradeFolderTests(unittest.TestCase):
    def test_older_install_keeps_its_folder_and_new_version_goes_beside_it(self):
        with tempfile.TemporaryDirectory(prefix='DS upgrade fixture ') as directory:
            root = Path(directory)
            exe = root / 'upgrade-folder.exe'
            compiled = subprocess.run([str(CSC), '/nologo', '/target:exe', '/platform:x64', '/codepage:65001',
                '/main:DeepSteamInstaller.InstallerUpgradeFolderTests', '/out:' + str(exe),
                '/reference:System.Windows.Forms.dll', '/reference:System.Drawing.dll',
                '/reference:System.IO.Compression.dll', '/reference:System.IO.Compression.FileSystem.dll',
                '/reference:System.Runtime.Serialization.dll', str(ROOT / 'installer/DeepSteamSetup.cs'), str(ROOT / 'installer/SetupText.cs'),
                str(ROOT / 'tests/release/InstallerUpgradeFolderTests.cs')], capture_output=True, timeout=120)
            self.assertEqual(compiled.returncode, 0, compiled.stdout.decode('utf-8', 'replace'))
            result = subprocess.run([str(exe), str(root / 'fixture')], capture_output=True, timeout=60)
            self.assertEqual(result.returncode, 0, result.stderr.decode('utf-8', 'replace'))
            self.assertIn(b'PASS 11 assertions', result.stdout)


if __name__ == '__main__':
    unittest.main(verbosity=2)
