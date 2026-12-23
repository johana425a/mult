"""The learner asks while everything behind the screens is at work: see harness_busy_app_smoke.py (ADR 0104, cases 16, 24 and 28)."""
import json
import os
import subprocess
import sys

import pytest

from tests.test_direct_models_chain import NODE, ROOT, backend_port_taken


@pytest.mark.skipif(not NODE or not (ROOT / 'integration/harness/node_modules').is_dir(),
                    reason='needs Node.js and the dependencies of the Harness Host')
def test_a_question_never_waits_for_the_work_behind_the_screens():
    if backend_port_taken():
        pytest.skip('a DeepSteam is running on this computer')
    result = subprocess.run([sys.executable, '-I', '-B', str(ROOT / 'tests/harness_busy_app_smoke.py')], cwd=ROOT,
                            env={**os.environ, 'PYTHONUTF8': '1'}, capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=600)
    assert result.returncode == 0, (result.stdout + result.stderr)[-6000:]
    told = json.loads(result.stdout.splitlines()[-1])
    # A stopped answer writes nothing more, and the question right after it is answered.
    assert (told['stopped'], told['late'], told['cut']) == ('cancelled', '', 1)
    assert told['after'] == ['completed', 'ANSWER to QUESTION-after']
    assert len(told['asked']) == len(set(told['asked'])), told['asked']
    # All of the other work is done in the end, and nothing goes on asking after it.
    assert {kind for kind, _ in told['work']} == {'book', 'document-text', 'library', 'material-notes', 'memory'}
    assert {state for _, state in told['work']} == {'done'} and told['unseen'] == 0
