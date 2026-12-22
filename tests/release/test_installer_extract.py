"""Unpack a small package with the compiled installer code."""
from pathlib import Path
import hashlib
import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
import zipfile

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'installer'))
CSC = Path('C:/Windows/Microsoft.NET/Framework64/v4.0.30319/csc.exe')
MANIFEST = 'installer/payload-manifest.json'


def build_package(work: Path, *, damaged: str = '') -> tuple[Path, Path]:
    """A payload of many small files and one large one, with its manifest and trailer."""
    from build_standalone_release import TRAILER_MAGIC
    contents = {f'installer/{name}-DeepSteam.ps1': b'# fixture\r\n' for name in ('Install', 'Start', 'Stop')}
    contents |= {f'many/{index}.txt': f'file {index}\n'.encode() * (index % 50) for index in range(400)}
    contents['runtime/blob.bin'] = os.urandom(3 * 1024 * 1024 + 17)
    rows = [{'path': name, 'bytes': len(data), 'sha256': hashlib.sha256(data).hexdigest()} for name, data in contents.items()]
    contents[MANIFEST] = json.dumps({'files': rows}).encode()
    if damaged:
        contents[damaged] = contents[damaged][::-1]
    source, archive, package = work / 'source', work / 'payload.zip', work / 'package.exe'
    with zipfile.ZipFile(archive, 'w', zipfile.ZIP_DEFLATED) as output:
        for name, data in contents.items():
            output.writestr(name, data)
            file = source / name
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_bytes(data)
    payload = archive.read_bytes()
    program = b'MZ' + bytes(4094)
    package.write_bytes(program + payload + struct.pack('<16sQQ32s', TRAILER_MAGIC, len(program), len(payload),
                                                        hashlib.sha256(payload).digest()))
    return package, source


@unittest.skipUnless(os.name == 'nt' and CSC.is_file(), 'needs csc.exe on Windows')
class InstallerExtractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.work = Path(tempfile.mkdtemp(prefix='DS extract fixture '))
        cls.addClassCleanup(shutil.rmtree, cls.work, ignore_errors=True)
        cls.harness = cls.work / 'extract-harness.exe'
        compiled = subprocess.run([str(CSC), '/nologo', '/target:exe', '/platform:x64', '/codepage:65001',
            '/main:DeepSteamInstaller.InstallerExtractTests', '/out:' + str(cls.harness),
            '/reference:System.Windows.Forms.dll', '/reference:System.Drawing.dll',
            '/reference:System.IO.Compression.dll', '/reference:System.IO.Compression.FileSystem.dll',
            '/reference:System.Runtime.Serialization.dll', str(ROOT / 'installer/DeepSteamSetup.cs'),
            str(ROOT / 'installer/SetupText.cs'), str(ROOT / 'tests/release/InstallerExtractTests.cs')],
            capture_output=True, timeout=120)
        if compiled.returncode:
            raise AssertionError(compiled.stdout.decode('utf-8', 'replace'))

    def unpack(self, mode: str, **options) -> None:
        work = self.work / mode
        work.mkdir()
        package, source = build_package(work, **options)
        result = subprocess.run([str(self.harness), mode, str(package), str(work / 'app'), str(source)],
                                capture_output=True, timeout=120)
        output = (result.stdout + result.stderr).decode('utf-8', 'replace')
        self.assertEqual(result.returncode, 0, output)
        self.assertIn('PASS', output)

    def test_every_file_is_placed_checked_and_listed(self):
        self.unpack('all')

    def test_contents_that_differ_from_the_manifest_are_refused(self):
        self.unpack('damaged', damaged='many/201.txt')

    def test_a_file_that_cannot_be_placed_stops_the_installation(self):
        self.unpack('blocked')

    def test_cancelling_leaves_no_unfinished_file(self):
        self.unpack('cancel')


if __name__ == '__main__':
    unittest.main(verbosity=2)
