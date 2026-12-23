"""The app is closed while a textbook is read for a plan, and goes on by itself (ADR 0104, cases 7, 8, 13 and 22).

The child process (harness_closed_app_smoke.py) is the backend of the app, with
the real Host beside it. The
provider is a server of this test, so it sees every request of both runs.
"""
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import threading
import time

import pytest

from tests.test_host_transport import NODE, provider  # noqa: F401
from tests.test_material_notes import Model

ROOT = Path(__file__).resolve().parents[1]

@pytest.mark.skipif(not NODE or not (ROOT / 'integration/harness/node_modules').is_dir(),
                    reason='needs Node.js and the dependencies of the Harness Host')
def test_notes_go_on_after_the_app_was_closed(tmp_path, provider):  # noqa: F811
    began, parts = threading.Semaphore(0), []
    closed = threading.Event()

    def reply(request):
        prompt = json.loads(request.body)['messages'][-1]['content']
        first = re.search(r'标记\d+', prompt)[0]
        with guard:
            parts.append(first)
            held = len(parts) > 1 and not closed.is_set()
        began.release()
        if held:
            closed.wait(60)  # Being answered when the app is closed.
            return
        chunk = {'id': 'c', 'object': 'chat.completion.chunk', 'created': 1, 'model': 'fixture-model',
                 'choices': [{'index': 0, 'delta': {'role': 'assistant', 'content': Model.notes(prompt)}, 'finish_reason': None}]}
        end = {**chunk, 'choices': [{'index': 0, 'delta': {}, 'finish_reason': 'stop'}], 'usage': {'prompt_tokens': 1, 'completion_tokens': 1, 'total_tokens': 2}}
        request.begin()
        request.part(f'data: {json.dumps(chunk)}\n\ndata: {json.dumps(end)}\n\ndata: [DONE]\n\n')
        request.part('')
    guard = threading.Lock()
    provider.reply = reply

    def run(first):
        return subprocess.Popen([sys.executable, '-I', '-B', str(ROOT / 'tests/harness_closed_app_smoke.py'), str(tmp_path), provider.url, 'first' if first else 'second'],
                                cwd=ROOT, env={**os.environ, 'PYTHONUTF8': '1'}, stdout=subprocess.PIPE, text=True, encoding='utf-8')
    one = run(True)
    host = int(next(line for line in one.stdout if line.startswith('host ')).split()[1])
    for _ in range(3):
        assert began.acquire(timeout=60), one.poll()
    time.sleep(1)  # The first part is kept meanwhile.
    before = list(parts)
    one.kill()
    os.kill(host, 9 if os.name != 'nt' else 15)
    one.wait(20)
    closed.set()
    two = run(False)
    try:
        out, _ = two.communicate(timeout=120)
    finally:
        two.kill()
    told = json.loads(out.splitlines()[-1])
    assert told['complete'] and told['unread'] == '' and told['left'] == []
    assert all(title.startswith('生物化学.pdf 第 ') for title in told['titles'])
    after = parts[len(before):]
    # The finished part is not asked for again. The ones that were cut off are, once.
    assert before[0] not in after and set(before[1:]) <= set(after)
    assert len(after) == len(set(after)) and len(set(parts)) == len(told['titles'])
    # Only the name of the model's entry is kept with the work, never its key.
    kept = [path.read_text('utf8') for path in tmp_path.rglob('background-work/**/*.json')]
    assert kept and any('"profile_id":"fixture"' in text for text in kept) and not any('sk-' in text for text in kept)
