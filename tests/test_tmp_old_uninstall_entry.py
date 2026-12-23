"""Temporary: what the uninstall entry of the present setup does in a folder named in Chinese."""
from pathlib import Path
import base64, shutil, subprocess, tempfile, unittest
ROOT = Path(__file__).resolve().parents[1]
CSC = Path('C:/Windows/Microsoft.NET/Framework64/v4.0.30319/csc.exe')
class Old(unittest.TestCase):
    def test_old(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); here = ROOT / '.github/ci/whole_tasks'
            for name in ('DeepSteamSetup-old.cs', 'OldEntry.cs'): shutil.copyfile(here / (name + '.txt'), root / name)
            built = subprocess.run([str(CSC), '/nologo', '/target:exe', '/platform:x64', '/codepage:65001', '/main:DeepSteamInstaller.OldEntry', '/out:' + str(root / 'old.exe'),
                '/reference:System.Windows.Forms.dll', '/reference:System.Drawing.dll', '/reference:System.IO.Compression.dll', '/reference:System.IO.Compression.FileSystem.dll',
                '/reference:System.Runtime.Serialization.dll', str(root / 'DeepSteamSetup-old.cs'), str(ROOT / 'installer/SetupText.cs'), str(root / 'OldEntry.cs')], capture_output=True, timeout=90)
            self.assertEqual(built.returncode, 0, built.stdout.decode('utf-8', 'replace')[-3000:])
            done = subprocess.run([str(root / 'old.exe'), str(root)], capture_output=True, timeout=60)
            lines = done.stdout.decode('utf-8', 'replace').splitlines()
            told = [line if ' ' in line or not line.endswith('=') and len(line) < 12 else line for line in lines]
            said = []
            for line in told:
                try: said.append(ascii(base64.b64decode(line, validate=True).decode('utf-8')))
                except Exception: said.append(line)
            self.fail(f'exit {done.returncode}: ' + ' | '.join(said) + done.stderr.decode('utf-8', 'replace')[-800:])
if __name__ == '__main__': unittest.main()
