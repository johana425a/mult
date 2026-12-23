"""The app is closed while a textbook is read, and goes on by itself (ADR 0104, cases 7, 8, 13 and 22).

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
pytestmark = pytest.mark.skipif(not NODE or not (ROOT / 'integration/harness/node_modules').is_dir(),
                                reason='needs Node.js and the dependencies of the Harness Host')


def app(folder, url, run, what):
    """One run of the app, and the process of its Host."""
    process = subprocess.Popen([sys.executable, '-I', '-B', str(ROOT / 'tests/harness_closed_app_smoke.py'), str(folder), url, run, what],
                               cwd=ROOT, env={**os.environ, 'PYTHONUTF8': '1'}, stdout=subprocess.PIPE, text=True, encoding='utf-8')
    return process, int(next(line for line in process.stdout if line.startswith('host ')).split()[1])


def close(process, host):
    """As the task manager does it: nobody is told, and nothing can be tidied up."""
    process.kill()
    os.kill(host, 9 if os.name != 'nt' else 15)
    process.wait(20)


def what_came_of_it(folder, url, what):
    process, host = app(folder, url, 'second', what)
    try:
        out, _ = process.communicate(timeout=120)
    except subprocess.TimeoutExpired:
        close(process, host)
        out, _ = process.communicate()
        # Where it stands: the app has written its own stacks to stderr.
        kept = [json.loads(path.read_text('utf8')) for path in folder.rglob('background-work/**/work.json')]
        left = [{name: work.get(name) for name in ('key', 'state', 'reason', 'round', 'grant', 'steps', 'missing')} for work in kept]
        log = (folder / 'host.log').read_text('utf8', errors='replace')[-4000:]
        pytest.fail(f'The second app did not end. It said: {out!r}\nThe ledger: {json.dumps(left, ensure_ascii=False)}\nThe Host: {log}')
    finally:
        process.kill()
    return json.loads(out.splitlines()[-1])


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

    one = app(tmp_path, provider.url, 'first', 'notes')
    for _ in range(3):
        assert began.acquire(timeout=60), one[0].poll()
    time.sleep(1)  # The first part is kept meanwhile.
    before = list(parts)
    close(*one)
    closed.set()
    told = what_came_of_it(tmp_path, provider.url, 'notes')
    assert told['complete'] and told['unread'] == '' and told['left'] == []
    assert all(title.startswith('生物化学.pdf 第 ') for title in told['titles'])
    after = parts[len(before):]
    # The finished part is not asked for again. The ones that were cut off are, once.
    assert before[0] not in after and set(before[1:]) <= set(after)
    assert len(after) == len(set(after)) and len(set(parts)) == len(told['titles'])
    # Only the name of the model's entry is kept with the work, never its key.
    kept = [path.read_text('utf8') for path in tmp_path.rglob('background-work/**/*.json')]
    assert kept and any('"profile_id":"fixture"' in text for text in kept) and not any('sk-' in text for text in kept)


def test_a_long_document_is_read_to_its_end_after_the_app_was_closed(tmp_path, provider):  # noqa: F811
    process, host = app(tmp_path, provider.url, 'first', 'document')
    assert any(line.startswith('far enough') for line in process.stdout)
    close(process, host)
    log = tmp_path / 'requests.txt'
    before = log.read_text().split()
    told = what_came_of_it(tmp_path, provider.url, 'document')
    begin, *rest = log.read_text().split()[len(before):]
    assert told == {'titles': ['book.pdf'], 'state': 'ready', 'units': 160, 'again': False}
    # It goes on from what was kept a moment before, not from the first page.
    assert int(begin) > 30 and 'first' not in rest, (begin, rest)


def test_a_book_is_written_on_after_the_app_was_closed(tmp_path, provider):  # noqa: F811
    process, host = app(tmp_path, provider.url, 'first', 'book')
    assert any(line.startswith('far enough') for line in process.stdout)
    close(process, host)
    log = tmp_path / 'blocks.txt'
    before = log.read_text().split()
    told = what_came_of_it(tmp_path, provider.url, 'book')
    after = log.read_text().split()[len(before):]
    assert told == {'titles': ['Enzymes'], 'states': ['ready'] * 3, 'book': 'ready'}
    # A block that was finished is not written, and paid for, again. The one that was cut off is.
    assert set(before) & set(after) <= {before[-1]} and len(after) == len(set(after))


def test_a_lecture_is_written_down_after_the_app_was_closed(tmp_path, provider):  # noqa: F811
    process, host = app(tmp_path, provider.url, 'first', 'lecture')
    assert any(line.startswith('far enough') for line in process.stdout)
    close(process, host)
    told = what_came_of_it(tmp_path, provider.url, 'lecture')
    assert told == {'titles': ['第三讲'], 'status': 'ready', 'words': 'This is piece 0. This is piece 1. This is piece 2.'}
    # A piece that was understood is not paid for again. The one that was cut off is, once.
    assert (tmp_path / 'pieces.txt').read_text().splitlines() == ['piece 0', 'piece 1', 'piece 1', 'piece 2']


def test_files_are_added_to_a_knowledge_base_after_the_app_was_closed(tmp_path, provider):  # noqa: F811
    embedded, reached, closed = [], threading.Event(), threading.Event()

    def reply(request):
        texts = json.loads(request.body)['input']
        texts = [texts] if isinstance(texts, str) else texts
        embedded.extend(marks := re.findall(r'mark-(\w+)', ' '.join(texts)))
        if 'b9' in marks and not closed.is_set():
            reached.set()
            closed.wait(60)  # Being embedded when the app is closed.
            return
        data = [{'index': at, 'object': 'embedding', 'embedding': [1.0, at + 1.0, 0.5, 0.25]} for at in range(len(texts))]
        request.answer(200, json.dumps({'object': 'list', 'model': 'fixture-embedding', 'data': data, 'usage': {'prompt_tokens': 1, 'total_tokens': 1}}).encode())
    provider.reply = reply

    one = app(tmp_path, provider.url, 'first', 'library')
    assert reached.wait(90), one[0].poll()
    before = list(embedded)
    close(*one)
    closed.set()
    told = what_came_of_it(tmp_path, provider.url, 'library')
    assert told == {'titles': ['生化'] * 2, 'files': sorted(['a0.md', 'a1.md', *(f'b{number}.md' for number in range(16))]), 'progress': 'completed', 'found': True}
    # What was answered is not paid for again. The part that was cut off is, once.
    after = embedded[len(before):]
    assert not {'a0', 'b10', 'b14'} & set(after) and {'a0', 'b10', 'b14'} < set(before) and after.count('b9') == 1, (before, after)
    kept = [path.read_text('utf8') for path in tmp_path.rglob('background-work/**/*.json')]
    assert kept and not any('sk-' in text or str(tmp_path) in text for text in kept)


def test_the_memory_is_checked_to_its_end_after_the_app_was_closed(tmp_path, provider):  # noqa: F811
    """The first part removes a line. The parts after it still mean the lines that they were shown."""
    asked, reached, closed = [], threading.Event(), threading.Event()

    def reply(request):
        prompt = json.loads(request.body)['messages'][-1]['content']
        asked.append(prompt)
        if len(asked) == 2 and not closed.is_set():
            reached.set()
            closed.wait(60)
            return
        edits = [{'op': 'delete', 'line_start': 4, 'line_end': 4, 'reason': 'wrong'}] if len(asked) == 1 else []
        chunk = {'id': 'c', 'object': 'chat.completion.chunk', 'created': 1, 'model': 'fixture-model',
                 'choices': [{'index': 0, 'delta': {'role': 'assistant', 'content': json.dumps({'edits': edits})}, 'finish_reason': None}]}
        end = {**chunk, 'choices': [{'index': 0, 'delta': {}, 'finish_reason': 'stop'}], 'usage': {'prompt_tokens': 1, 'completion_tokens': 1, 'total_tokens': 2}}
        request.begin()
        request.part(f'data: {json.dumps(chunk)}\n\ndata: {json.dumps(end)}\n\ndata: [DONE]\n\n')
        request.part('')
    provider.reply = reply

    one = app(tmp_path, provider.url, 'first', 'memory')
    assert reached.wait(90), one[0].poll()
    close(*one)
    closed.set()
    told = what_came_of_it(tmp_path, provider.url, 'memory')
    assert told == {'titles': ['L2/notebook'] * 2, 'entries': [f'mark-{number}' for number in range(1, 12)], 'left': []}
    first, cut_off, *after = asked
    # The finished part is not paid for again. The one that was cut off is asked once more, word for word.
    assert first not in after and after.count(cut_off) == 1 and after[0] == cut_off
    assert len(after) == len(set(after))
