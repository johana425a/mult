"""The installer a workflow job tests must be the one that was built, whole."""
from pathlib import Path
import contextlib
import hashlib
import io
import re
import sys
import tempfile
import unittest
import zipfile

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / '.github/ci'))
import installer_artifact  # noqa: E402

WORKFLOW = ROOT / '.github/workflows/windows-installer.yml'


class InstallerArtifactTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix='deepsteam-artifact-')
        self.addCleanup(folder.cleanup)
        self.out = Path(folder.name) / 'setup'
        stream = io.BytesIO()
        with zipfile.ZipFile(stream, 'w') as package:
            package.writestr('DeepSteam-Setup.exe', b'MZ' + bytes(5000))
        self.whole = stream.getvalue()

    def download(self, *deliveries: bytes, digest: str | None = None):
        """Each delivery is what one attempt writes to disk; returns the files and what is left over."""
        remaining = list(deliveries)
        artifact = {'id': 1, 'size_in_bytes': len(self.whole),
                    'digest': digest if digest is not None else 'sha256:' + hashlib.sha256(self.whole).hexdigest()}
        self.log = io.StringIO()
        with contextlib.redirect_stdout(self.log):
            files = installer_artifact.download('7', self.out, find=lambda run: artifact, pause=0,
                                                fetch=lambda artifact, archive: archive.write_bytes(remaining.pop(0)))
        return files, remaining

    def test_a_whole_download_is_unpacked_once(self):
        files, remaining = self.download(self.whole, b'')
        self.assertEqual([file.name for file in files], ['DeepSteam-Setup.exe'])
        self.assertEqual(files[0].stat().st_size, 5002)
        self.assertEqual(len(remaining), 1)
        self.assertEqual([file.name for file in self.out.iterdir()], ['DeepSteam-Setup.exe'])

    def test_a_download_that_broke_off_is_tried_again(self):
        files, _ = self.download(self.whole[:2000], self.whole)
        self.assertEqual(files[0].stat().st_size, 5002)
        self.assertIn('incomplete or damaged', self.log.getvalue())

    def test_a_download_that_stays_broken_fails_here(self):
        with self.assertRaisesRegex(SystemExit, 'could not be downloaded whole'):
            self.download(b'', self.whole[:2000], self.whole[:-1] + b'?')
        self.assertEqual(list(self.out.iterdir()), [])

    def test_an_artifact_without_a_recorded_hash_is_refused(self):
        with self.assertRaisesRegex(SystemExit, 'no SHA-256'):
            self.download(self.whole, digest='')

    def test_every_job_gets_the_installer_through_this_script(self):
        steps = re.split(r'\n      - ', WORKFLOW.read_text('utf-8'))
        unchecked = [step for step in steps if 'actions/download-artifact' in step and 'pattern: component-*' not in step]
        self.assertEqual(unchecked, [])
        self.assertEqual(sum('installer_artifact.py --run' in step for step in steps), 5)


if __name__ == '__main__':
    unittest.main(verbosity=2)
