"""The whole chain over both ways: see harness_direct_models_smoke.py."""
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
NODE = os.environ.get('DEEPSTEAM_TEST_NODE') or shutil.which('node')


def backend_port_taken():
    with socket.socket() as probe:
        probe.settimeout(1)
        return probe.connect_ex(('127.0.0.1', 8011)) == 0


@pytest.mark.skipif(not NODE or not (ROOT / 'integration/harness/node_modules').is_dir(),
                    reason='needs Node.js and the dependencies of the Harness Host')
def test_the_provider_gets_the_same_requests_over_both_ways():
    if backend_port_taken():
        pytest.skip('a DeepSteam is running on this computer')
    paths = [str(ROOT / 'upstream/DeepTutor'), str(ROOT), os.environ.get('PYTHONPATH', '')]
    result = subprocess.run([sys.executable, '-B', str(ROOT / 'tests/harness_direct_models_smoke.py')], cwd=ROOT,
                            env={**os.environ, 'PYTHONPATH': os.pathsep.join(filter(None, paths)), 'PYTHONUTF8': '1'},
                            capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=600)
    assert result.returncode == 0 and 'PASS - ' in result.stdout, (result.stdout + result.stderr)[-6000:]
