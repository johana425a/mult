"""Exercise the candidate finalization branches with a tiny synthetic payload."""
import contextlib
import hashlib
import io
import json
from pathlib import Path
import struct
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'installer'))
import build_standalone_release as builder


class CandidateFinalizationTests(unittest.TestCase):
    def run_candidate(self, embedded, changed=False):
        with tempfile.TemporaryDirectory(prefix='DS packaging fixture ') as directory:
            base = Path(directory)
            source_root = base / 'source'; source_root.mkdir()
            runtime = base / 'runtime'; runtime.mkdir()
            out = base / 'fixture.candidate'
            identity = {'root': str(source_root), 'tree_sha256': 'original', 'files': 1}
            later = {**identity, 'tree_sha256': 'changed'} if changed else dict(identity)
            def compile_stub(path):
                path.write_bytes(b'SYNTHETIC-NOT-AN-EXECUTABLE')
            def zip_stub(files, links, version, archive, log, binding):
                archive.write_bytes(b'SYNTHETIC-PAYLOAD')
                return []
            def self_test_stub(args, **kwargs):
                Path(args[-1]).write_text('PASS synthetic fixture only', 'utf-8')
                return type('Result', (), {'returncode': 0})()
            with patch.object(builder, 'ROOT', runtime), \
                 patch.object(builder.release_gate, 'source_identity', side_effect=[identity, later]), \
                 patch.object(builder.release_gate, 'runtime_binding', return_value={'source': identity}), \
                 patch.object(builder.release_gate, 'begin') as begin, \
                 patch.object(builder, 'scan', return_value=([], [], {}, [], 'frontend')), \
                 patch.object(builder, 'program_version', return_value='fixture'), \
                 patch.object(builder, 'compile_exe', side_effect=compile_stub), \
                 patch.object(builder, 'build_zip', side_effect=zip_stub), \
                 patch.object(builder.subprocess, 'run', side_effect=self_test_stub), \
                 patch.object(builder, 'MAX_PE_BYTES', 10000 if embedded else 1), \
                 patch.object(sys, 'argv', ['build', '--candidate-only', '--source-root', str(source_root), '--out', str(out)]), \
                 contextlib.redirect_stdout(io.StringIO()):
                result = builder.main()
            report = json.loads((out / 'build-report.json').read_text('utf-8'))
            self.assertEqual(result, 1 if changed else 0)
            self.assertEqual(begin.call_count, 0 if changed else 1)
            self.assertEqual(report['source_binding']['source'], identity)
            self.assertEqual(report['self_test_exit'], 0)
            self.assertEqual('embedded' in report['container'], embedded)
            self.assertEqual((out / 'DeepSteam-Setup-fixture-x64.payload.dat').exists(), not embedded)
            if not changed:
                self.assertEqual(begin.call_args.args[0], str(source_root))
                self.assertEqual(len(begin.call_args.args[1]), 1 if embedded else 2)

    def test_embedded_payload_retains_source_identity(self):
        self.run_candidate(True)

    def test_sidecar_payload_retains_source_identity(self):
        self.run_candidate(False)

    def test_source_drift_still_blocks_candidate(self):
        self.run_candidate(True, changed=True)

    def build_layout(self, embedded, signer):
        """Run the builder with stubs; signing appends a marker so its order can be checked."""
        with tempfile.TemporaryDirectory(prefix='DS layout fixture ') as directory:
            base = Path(directory)
            source_root = base / 'source'; source_root.mkdir()
            runtime = base / 'runtime'; runtime.mkdir()
            out = base / 'fixture.candidate'
            identity = {'root': str(source_root), 'tree_sha256': 'original', 'files': 1}
            signed = []
            def compile_stub(path):
                path.write_bytes(b'MZ-SYNTHETIC-PROGRAM')
            def zip_stub(files, links, version, archive, log, binding):
                archive.write_bytes(b'SYNTHETIC-PAYLOAD')
                return []
            def run_stub(args, **kwargs):
                if '-Path' in args:
                    target = Path(args[args.index('-Path') + 1])
                    signed.append((target.name, target.read_bytes()))
                    with open(target, 'ab') as stream:
                        stream.write(b'+SIGNATURE')
                else:
                    Path(args[-1]).write_text('PASS synthetic fixture only', 'utf-8')
                return type('Result', (), {'returncode': 0})()
            argv = ['build', '--candidate-only', '--source-root', str(source_root), '--out', str(out)]
            if signer:
                argv += ['--signer', 'sign.ps1']
            with patch.object(builder, 'ROOT', runtime), \
                 patch.object(builder.release_gate, 'source_identity', side_effect=[identity, identity]), \
                 patch.object(builder.release_gate, 'runtime_binding', return_value={'source': identity}), \
                 patch.object(builder.release_gate, 'begin'), \
                 patch.object(builder, 'scan', return_value=([], [], {}, [], 'frontend')), \
                 patch.object(builder, 'program_version', return_value='fixture'), \
                 patch.object(builder, 'compile_exe', side_effect=compile_stub), \
                 patch.object(builder, 'build_zip', side_effect=zip_stub), \
                 patch.object(builder.subprocess, 'run', side_effect=run_stub), \
                 patch.object(builder, 'MAX_PE_BYTES', 10000 if embedded else 1), \
                 patch.object(sys, 'argv', argv), contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(builder.main(), 0)
            report = json.loads((out / 'build-report.json').read_text('utf-8'))
            self.assertEqual(report['signed'], signer)
            self.assertEqual(list(out.glob('*.exe')), [out / 'DeepSteam-Setup-fixture-x64.exe'])
            return (out / 'DeepSteam-Setup-fixture-x64.exe').read_bytes(), signed

    def parse_embedded(self, data, signature=b''):
        body = data[:len(data) - len(signature)]
        self.assertTrue(data.endswith(signature))
        magic, offset, length, digest = struct.unpack('<16sQQ32s', body[-64:])
        self.assertEqual(magic, builder.TRAILER_MAGIC)
        self.assertEqual(body[offset:offset + length], b'SYNTHETIC-PAYLOAD')
        self.assertEqual(offset + length + 64, len(body))
        self.assertEqual(digest, hashlib.sha256(b'SYNTHETIC-PAYLOAD').digest())
        magic, boot_offset, boot_length, boot_digest = struct.unpack('<16sQQ32s', body[offset - 64:offset])
        self.assertEqual(magic, builder.BOOT_MAGIC)
        self.assertEqual(boot_offset + boot_length + 64, offset)
        copy = body[boot_offset:boot_offset + boot_length]
        self.assertEqual(hashlib.sha256(copy).digest(), boot_digest)
        self.assertEqual(body[:boot_offset], b'MZ-SYNTHETIC-PROGRAM')
        return copy

    def test_unsigned_layout_carries_program_copy(self):
        data, signed = self.build_layout(True, False)
        self.assertEqual(signed, [])
        self.assertEqual(self.parse_embedded(data), b'MZ-SYNTHETIC-PROGRAM')

    def test_signer_signs_program_copy_then_whole_installer(self):
        data, signed = self.build_layout(True, True)
        self.assertEqual([name for name, _ in signed], ['DeepSteam.exe', 'DeepSteam-Setup-fixture-x64.exe'])
        self.assertEqual(signed[0][1], b'MZ-SYNTHETIC-PROGRAM')
        self.assertEqual(self.parse_embedded(data, b'+SIGNATURE'), b'MZ-SYNTHETIC-PROGRAM+SIGNATURE')

    def test_signer_signs_small_program_beside_payload_file(self):
        data, signed = self.build_layout(False, True)
        self.assertEqual([name for name, _ in signed], ['DeepSteam.exe'])
        self.assertEqual(data, b'MZ-SYNTHETIC-PROGRAM+SIGNATURE')


if __name__ == '__main__':
    unittest.main(verbosity=2)
