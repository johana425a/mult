"""Sign a small installer layout with a throwaway certificate and check the installer still reads it.

Covers the layout of build_standalone_release.append_payload: program | program copy | boot record |
payload | trailer, then an Authenticode certificate table that signtool adds after up to 7 bytes of
alignment. The compiled installer must pass --self-test, write the signed program copy as
DeepSteam.exe, refuse a changed copy, and still read an unsigned and an older (no copy) layout.
"""
from pathlib import Path
import hashlib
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
POWERSHELL = Path(os.environ.get('SystemRoot', 'C:/Windows')) / 'System32/WindowsPowerShell/v1.0/powershell.exe'
REQUIRED = ('installer/Install-DeepSteam.ps1', 'installer/Start-DeepSteam.ps1', 'installer/Stop-DeepSteam.ps1')


def signtool() -> Path | None:
    kits = Path(os.environ.get('ProgramFiles(x86)', 'C:/Program Files (x86)')) / 'Windows Kits/10/bin'
    found = sorted(kits.glob('10.*/x64/signtool.exe'), key=lambda p: [int(x) for x in p.parent.parent.name.split('.')])
    return found[-1] if found else None


def powershell(script: str) -> str:
    # A PowerShell 7 parent's module path breaks Windows PowerShell 5.1's certificate drive.
    env = {key: value for key, value in os.environ.items() if key.upper() != 'PSMODULEPATH'}
    result = subprocess.run([str(POWERSHELL), '-NoLogo', '-NoProfile', '-NonInteractive', '-Command', script],
                            capture_output=True, text=True, timeout=120, env=env)
    if result.returncode:
        raise RuntimeError(result.stderr)
    return result.stdout.strip()


def certificate_table(path: Path) -> tuple[int, int]:
    data = path.read_bytes()[:4096]
    pe = struct.unpack_from('<I', data, 0x3C)[0]
    magic = struct.unpack_from('<H', data, pe + 24)[0]
    directories = pe + 24 + (112 if magic == 0x20B else 96)
    return struct.unpack_from('<II', data, directories + 4 * 8)


@unittest.skipUnless(os.name == 'nt' and CSC.is_file() and signtool(), 'needs csc.exe and signtool.exe on Windows')
class InstallerSignatureLayoutTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import build_standalone_release as builder
        cls.builder = builder
        cls.work = Path(tempfile.mkdtemp(prefix='DS signature fixture '))
        cls.program = cls.work / 'program.exe'
        builder.compile_exe(cls.program)
        cls.harness = cls.work / 'layout-harness.exe'
        compiled = subprocess.run([str(CSC), '/nologo', '/target:exe', '/platform:x64', '/codepage:65001',
            '/main:DeepSteamInstaller.InstallerSignatureLayoutTests', '/out:' + str(cls.harness),
            '/reference:System.Windows.Forms.dll', '/reference:System.Drawing.dll',
            '/reference:System.IO.Compression.dll', '/reference:System.IO.Compression.FileSystem.dll',
            '/reference:System.Runtime.Serialization.dll', str(ROOT / 'installer/DeepSteamSetup.cs'),
            str(ROOT / 'installer/SetupText.cs'), str(ROOT / 'tests/release/InstallerSignatureLayoutTests.cs')], capture_output=True, timeout=120)
        if compiled.returncode:
            raise AssertionError(compiled.stdout.decode('utf-8', 'replace'))
        cls.thumbprint = powershell(
            "(New-SelfSignedCertificate -Type CodeSigningCert -CertStoreLocation Cert:\\CurrentUser\\My "
            "-Subject 'CN=DeepSteam layout test (not trusted)' -NotAfter (Get-Date).AddDays(1)).Thumbprint")
        cls.signed_program = cls.work / 'signed-program.exe'
        shutil.copyfile(cls.program, cls.signed_program)
        cls.sign(cls.signed_program)

    @classmethod
    def tearDownClass(cls):
        powershell(f"Remove-Item -LiteralPath 'Cert:\\CurrentUser\\My\\{cls.thumbprint}' -ErrorAction SilentlyContinue")
        shutil.rmtree(cls.work, ignore_errors=True)

    @classmethod
    def sign(cls, path: Path) -> None:
        # No time stamp here: the test must not depend on a network service.
        result = subprocess.run([str(signtool()), 'sign', '/fd', 'sha256', '/sha1', cls.thumbprint, str(path)],
                                capture_output=True, text=True, timeout=600)
        if result.returncode:
            raise AssertionError(result.stdout + result.stderr)

    def payload(self, name: str, extra: int) -> tuple[Path, int, str]:
        archive = self.work / (name + '.zip')
        with zipfile.ZipFile(archive, 'w') as package:
            for entry in REQUIRED:
                package.writestr(entry, '# fixture\r\n')
            package.writestr(zipfile.ZipInfo('runtime/blob.bin'), os.urandom(5 * 1024 * 1024 + extra))
        return archive, archive.stat().st_size, hashlib.sha256(archive.read_bytes()).hexdigest()

    def layout(self, name: str, bootstrap: Path, sign: bool, residue: int) -> Path:
        """Build program | copy | record | payload | trailer with unsigned length % 8 == residue."""
        for extra in range(8):
            archive, size, digest = self.payload(name, extra)
            total = self.program.stat().st_size + bootstrap.stat().st_size + 64 + size + 64
            if total % 8 == residue:
                break
        package = self.work / (name + '.exe')
        shutil.copyfile(self.program, package)
        self.builder.append_payload(package, bootstrap.read_bytes(), archive, size, digest)
        self.assertEqual(package.stat().st_size % 8, residue)
        unsigned_length = package.stat().st_size
        if sign:
            self.sign(package)
            table, length = certificate_table(package)
            self.assertGreater(length, 0)
            self.assertEqual(table + length, package.stat().st_size)
            self.assertEqual(table - unsigned_length, (8 - residue) % 8)
        return package

    def run_checked(self, *command: str) -> str:
        result = subprocess.run([str(part) for part in command], capture_output=True, timeout=300)
        output = result.stdout.decode('utf-8', 'replace') + result.stderr.decode('utf-8', 'replace')
        self.assertEqual(result.returncode, 0, output)
        return output

    def self_test(self, package: Path) -> None:
        report = package.with_suffix('.self-test.txt')
        result = subprocess.run([str(package), '--self-test', str(report)], timeout=300)
        text = report.read_text('utf-8') if report.exists() else '(no report)'
        self.assertEqual(result.returncode, 0, text)
        self.assertTrue(text.startswith('PASS'), text)

    def signature_status(self, path: Path) -> str:
        return powershell(f"(Get-AuthenticodeSignature -LiteralPath '{path}').Status")

    def test_signed_layouts_with_and_without_alignment_padding(self):
        for residue in (0, 3):
            with self.subTest(residue=residue):
                package = self.layout(f'signed-{residue}', self.signed_program, True, residue)
                self.assertNotIn(self.signature_status(package), ('NotSigned', 'HashMismatch'))
                self.self_test(package)
                scratch = self.work / f'out-signed-{residue}'
                self.assertIn('PASS', self.run_checked(self.harness, 'check', package, self.signed_program, scratch))
                self.assertNotIn(self.signature_status(scratch / 'DeepSteam.exe'), ('NotSigned', 'HashMismatch'))

    def test_unsigned_layout(self):
        package = self.layout('unsigned', self.program, False, 5)
        self.assertEqual(self.signature_status(package), 'NotSigned')
        self.self_test(package)
        self.assertIn('PASS', self.run_checked(self.harness, 'check', package, self.program, self.work / 'out-unsigned'))

    def test_older_layout_without_program_copy(self):
        archive, size, digest = self.payload('older', 0)
        package = self.work / 'older.exe'
        shutil.copyfile(self.program, package)
        with open(package, 'ab') as output:
            offset = output.tell()
            output.write(archive.read_bytes())
            output.write(struct.pack('<16sQQ32s', self.builder.TRAILER_MAGIC, offset, size, bytes.fromhex(digest)))
        self.self_test(package)
        self.assertIn('PASS', self.run_checked(self.harness, 'check', package, self.program, self.work / 'out-older'))

    def test_changed_program_copy_is_refused(self):
        package = self.layout('tampered', self.signed_program, True, 0)
        data = bytearray(package.read_bytes())
        data[self.program.stat().st_size + 200] ^= 0xFF
        package.write_bytes(bytes(data))
        self.assertIn('PASS', self.run_checked(self.harness, 'tampered', package, '-', self.work / 'out-tampered'))


if __name__ == '__main__':
    unittest.main(verbosity=2)
