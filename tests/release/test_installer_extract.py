"""Unpack a small package with the compiled installer code."""
from pathlib import Path
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'installer'))
CSC = Path('C:/Windows/Microsoft.NET/Framework64/v4.0.30319/csc.exe')
MANIFEST = 'installer/payload-manifest.json'


def build_package(work: Path, *, damaged: str = '', bootstrap: bytes = bytes(64)) -> tuple[Path, Path]:
    """A payload of many small files and one large one, appended the way a release does it."""
    from build_standalone_release import append_payload
    contents = {f'installer/{name}-DeepSteam.ps1': b'# fixture\r\n' for name in ('Install', 'Start', 'Stop')}
    contents |= {f'many/{index}.txt': f'file {index}\n'.encode() * (index % 50) for index in range(400)}
    contents['runtime/blob.bin'] = os.urandom(5 * 1024 * 1024 + 17)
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
    package.write_bytes(b'MZ' + bytes(4094))
    append_payload(package, bootstrap, archive, len(payload), hashlib.sha256(payload).hexdigest())
    return package, source


@unittest.skipUnless(os.name == 'nt' and CSC.is_file(), 'needs csc.exe on Windows')
class InstallerExtractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.work = Path(tempfile.mkdtemp(prefix='DS extract fixture '))
        cls.addClassCleanup(shutil.rmtree, cls.work, ignore_errors=True)
        cls.harness = cls.compile('InstallerExtractTests', 'exe', ROOT / 'tests/release/InstallerExtractTests.cs')
        cls.program = cls.compile('Program', 'winexe').read_bytes()

    @classmethod
    def compile(cls, main: str, target: str, *sources: Path) -> Path:
        output = cls.work / (main + '.exe')
        compiled = subprocess.run([str(CSC), '/nologo', '/target:' + target, '/platform:x64', '/codepage:65001',
            '/main:DeepSteamInstaller.' + main, '/out:' + str(output),
            '/reference:System.Windows.Forms.dll', '/reference:System.Drawing.dll',
            '/reference:System.IO.Compression.dll', '/reference:System.IO.Compression.FileSystem.dll',
            '/reference:System.Runtime.Serialization.dll', str(ROOT / 'installer/DeepSteamSetup.cs'),
            str(ROOT / 'installer/SetupText.cs'), *map(str, sources)], capture_output=True, timeout=120)
        if compiled.returncode:
            raise AssertionError(compiled.stdout.decode('utf-8', 'replace'))
        return output

    def unpack(self, mode: str, *, keep: int | None = None, expected: str = '', **options) -> None:
        work = self.work / mode
        work.mkdir()
        package, source = build_package(work, **options)
        if keep is not None:
            package.write_bytes(package.read_bytes()[:keep])
        result = subprocess.run([str(self.harness), mode, str(package), str(work / 'app'), expected or str(source)],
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

    def test_a_file_that_a_virus_scanner_has_open_is_waited_for(self):
        self.unpack('held')

    def test_files_that_are_held_do_not_stop_the_others(self):
        self.unpack('line')

    def test_cancelling_leaves_no_unfinished_file(self):
        self.unpack('cancel')

    def test_a_download_that_broke_off_is_called_incomplete(self):
        self.unpack('cut', keep=5 * 1024 * 1024, expected='err.packageIncomplete')

    def test_a_program_without_its_payload_says_so(self):
        self.unpack('cut-program', keep=4096, expected='err.payloadMissingCompanion')

    def test_the_small_copy_in_the_package_unpacks(self):
        self.unpack('copy', bootstrap=self.program)

    def test_a_copy_that_cannot_be_started_is_not_needed(self):
        self.unpack('copy-unusable', bootstrap=b'MZ' + bytes(4094))

    def test_a_failure_in_the_copy_is_reported(self):
        self.unpack('copy-damaged', bootstrap=self.program, damaged='many/201.txt')

    def test_cancelling_reaches_the_copy(self):
        self.unpack('copy-cancel', bootstrap=self.program)


if __name__ == '__main__':
    unittest.main(verbosity=2)
