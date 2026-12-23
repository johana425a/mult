"""The backend does work of the Host's ledger, over the real routes (ADR 0104)."""
from __future__ import annotations

import asyncio
from collections import Counter
from contextlib import contextmanager
from itertools import count
import os
from pathlib import Path
import socket
import subprocess
import sys
import threading
import time

import pytest

from integration import awake, host_transport, model_connection
from integration import background_work as bg
from tests.test_host_transport import NODE, ROOT, TOKEN, provider  # noqa: F401

pytestmark = pytest.mark.skipif(not NODE or not (ROOT / 'integration/harness/node_modules/undici').is_dir(),
                                reason='needs Node.js and the packages of the Host')
#: The bundled Python knows no PYTHONPATH.
BACKEND = f'sys_path = {[str(ROOT), str(ROOT / "upstream/DeepTutor")]!r}' + '''
import sys; sys.path[:0] = sys_path
import asyncio, os, time
from pathlib import Path
from integration import background_work as bg, host_transport
host_transport._host_token = bg._host_token = lambda: os.environ['TOKEN']
done = Path(os.environ['DONE'])
async def steps(work): return [{'key': name} for name in ('a', 'b', 'c')]
async def run(step, work):
    with done.open('a') as file: file.write('+' + step['key'])
    if step['key'] == 'b' and sys.argv[1] == 'dies': await asyncio.sleep(60)
    return step['key'] * 2
async def product(work):
    parts = [await work.result(name) for name in 'abc']
    return parts if any(parts) else None
bg.define_work('book', bg.Kind(steps, run, product))
if sys.argv[1] == 'dies':
    asyncio.run(bg.request_work(workspace='home', key='k', kind='book', wanted_by='t'))
else: bg.start_runner()
print('ready', flush=True); time.sleep(60)
'''


class Host:
    """The ledger in a process of its own, which can be killed and started again."""

    def __init__(self, folder: Path):
        self.folder = folder / 'ledger'
        with socket.socket() as free:
            free.bind(('127.0.0.1', 0))
            self.port = free.getsockname()[1]
        self.start()

    def start(self):
        self.process = subprocess.Popen([NODE, str(ROOT / 'tests/background_work_runner.mjs'), TOKEN, str(self.folder), str(self.port)],
                                        stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, encoding='utf-8')
        assert self.process.stdout.readline().strip() == str(self.port)

    def kill(self):
        self.process.kill()
        self.process.wait(20)


@pytest.fixture
def host(tmp_path, monkeypatch):
    server = Host(tmp_path)
    monkeypatch.setenv('DEEPSTEAM_HARNESS_PORT', str(server.port))
    monkeypatch.setenv(model_connection.SWITCH, '1')
    for module in (bg, host_transport):
        monkeypatch.setattr(module, '_host_token', lambda: TOKEN)
    monkeypatch.setattr(bg, '_kinds', {})
    yield server
    server.kill()


def run(work):
    return asyncio.run(asyncio.wait_for(work, 40))


async def until(work_id, *states):
    while True:
        try:
            seen = await bg.seen_work(work_id, 'home')
            if seen['state'] in states:
                return seen
        except bg.HostAway:
            pass
        await asyncio.sleep(0.05)


def three(run_step, product=None, **more):
    async def steps(_work):
        return [{'key': name, 'title': 'Part ' + name} for name in 'abc']

    async def opened(work):
        parts = [await work.result(name) for name in 'abc']
        return parts if any(parts) else None  # Nothing is there before the first step.
    bg.define_work('book', bg.Kind(steps, run_step, product or opened, **more))


def ask(**more):
    return bg.request_work(**{'workspace': 'home', 'key': 'k', 'kind': 'book', 'wanted_by': 'test', **more})


async def asked(provider):  # noqa: F811
    async with host_transport.model_http_client() as client:
        answer = await client.post(provider.url + '/v1/chat/completions', headers={'Authorization': 'Bearer sk-1'}, json={'model': 'm'})
        answer.raise_for_status()
        return answer.json()['ok']


def test_work_is_done_beside_the_conversation_in_the_scope_it_names(host):
    threads, scopes, open_now, most = set(), [], [], []

    @contextmanager
    def scope(work):
        scopes.append(work.input['user'])
        yield

    async def step(step, work):
        threads.add(threading.current_thread().name)
        open_now.append(1)
        most.append(len(open_now))
        await asyncio.sleep(0.1)
        open_now.pop()
        return step['key'] + work.input['user']
    three(step, parallel=2, scope=scope)

    async def work():
        first, second = await asyncio.gather(ask(input={'user': 'u1'}), ask(input={'user': 'u1'}, wanted_by='other'))
        assert first['id'] == second['id']
        return await until(first['id'], 'done')
    seen = run(work())
    assert seen['result'] == ['au1', 'bu1', 'cu1'] and seen['progress']['done'] == 3
    assert threads == {'deepsteam-work-book'} and scopes == ['u1'] and max(most) == 2


def test_a_closed_lid_ends_no_wait_of_a_step(host, monkeypatch):
    ahead = [0.0]
    monkeypatch.setattr(awake, 'seconds', awake.AwakeClock(lambda: time.monotonic() + ahead[0]).seconds)

    async def step(step, _work):
        async def answer():
            ahead[0] += 3600  # Nobody looked at a clock for an hour.
            await asyncio.sleep(0.2)
            return step['key']
        return await asyncio.wait_for(answer(), 60)
    three(step)

    async def work():
        return await until((await ask())['id'], 'done')
    assert run(work())['result'] == ['a', 'b', 'c']


def test_a_killed_host_costs_no_step(host):
    ran, reached = [], threading.Event()

    async def step(step, _work):
        ran.append(step['key'])
        if step['key'] == 'b':
            reached.set()
            await asyncio.sleep(1)
        return step['key']
    three(step)

    async def work():
        asked = await ask()
        await asyncio.to_thread(reached.wait, 20)
        host.kill()
        await asyncio.sleep(1.5)  # The step ends while there is nobody to tell.
        host.start()
        return await until(asked['id'], 'done')
    assert run(work())['result'] == ['a', 'b', 'c']
    assert ran == ['a', 'b', 'c']


@pytest.mark.parametrize('lost', ['request', 'answer'])
def test_no_single_call_that_is_lost_ends_the_work(host, monkeypatch, lost):
    """Twenty pieces of work. The first one loses its first call to the Host, the second one its second, and so on."""
    ran, calls, loses, numbers, real = Counter(), Counter(), {}, count(1), bg._call

    async def steps(work):
        await begun(work)  # As books, documents and libraries do it.
        return [{'key': 'a'}, {'key': 'b'}]

    async def begun(work):
        return (await bg.seen_work(work.id, work.workspace))['steps']

    async def step(step, work):
        ran[work.id, step['key']] += 1

    async def product(work):
        return {'steps': len(there)} if (there := await begun(work)) else None
    bg.define_work('book', bg.Kind(steps, step, product))

    async def unsteady(method, path, *rest, **more):
        # The sign of life comes at any moment and is repeated anyway.
        if threading.current_thread().name != 'deepsteam-work-book' or path.endswith('/renew'):
            return await real(method, path, *rest, **more)
        work = path.split('/')[1]
        if work not in loses:
            loses[work] = next(numbers)
        calls[work] += 1
        gone = calls[work] == loses[work]
        if gone and lost == 'request':
            raise bg.HostAway('PermissionError')
        answer = await real(method, path, *rest, **more)
        if gone:
            raise bg.HostAway('ReadError')
        return answer
    monkeypatch.setattr(bg, '_call', unsteady)

    async def work():
        asked = [await ask(key=f'k{number}') for number in range(20)]
        return [await until(one['id'], *bg.ENDED) for one in asked]
    seen = run(work())
    assert [(one['state'], one['result']) for one in seen] == [('done', {'steps': 2})] * 20, seen
    # The last ones had no such call any more: each call of the way was lost once.
    assert any(calls[work] < number for work, number in loses.items()), (calls, loses)
    # And no step was done, and paid for, a second time.
    assert len(ran) == 40 and set(ran.values()) == {1}, ran


def test_a_killed_backend_goes_on_after_its_last_step(host, tmp_path):
    done = tmp_path / 'done'
    done.touch()
    env = {**os.environ, 'TOKEN': TOKEN, 'DONE': str(done)}

    def backend(how):
        process = subprocess.Popen([sys.executable, '-I', '-c', BACKEND, how], env=env, stdout=subprocess.PIPE, text=True, cwd=ROOT)
        assert process.stdout.readline().strip() == 'ready'
        return process
    first = backend('dies')
    try:
        for _ in range(200):
            if done.read_text() == '+a+b':
                break
            time.sleep(0.05)
    finally:
        first.kill()
        first.wait(20)
    second = backend('goes on')

    async def finished():
        while not (await bg._call('GET', '', params={'workspace': 'home'}))['work'][0]['result']:
            await asyncio.sleep(0.05)
        return (await bg._call('GET', '', params={'workspace': 'home'}))['work'][0]
    try:
        assert run(finished())['result'] == ['aa', 'bb', 'cc']
    finally:
        second.kill()
        second.wait(20)
    assert done.read_text() == '+a+b+b+c'


def test_a_stop_reaches_the_step_and_nothing_follows(host):
    ran, cut, reached = [], [], threading.Event()

    async def step(step, _work):
        ran.append(step['key'])
        reached.set()
        try:
            await asyncio.sleep(30)
        except asyncio.CancelledError:
            cut.append(step['key'])
            raise
    three(step)

    async def work():
        asked = await ask()
        await asyncio.to_thread(reached.wait, 20)
        began = time.monotonic()
        await bg._call('POST', f"/{asked['id']}/stop", {'workspace': 'home'})
        seen = await until(asked['id'], 'stopped')
        assert time.monotonic() - began < 3 and seen['reason'] is None
        assert (await ask())['state'] == 'stopped'  # Only the learner takes it up again.
    run(work())
    assert ran == cut == ['a']


def test_who_gives_up_waiting_leaves_what_has_not_begun(host):
    from deeptutor.services import background_work
    ran, reached, go_on = [], threading.Event(), threading.Event()

    async def step(step, work):
        ran.append(work.key + step['key'])
        reached.set()
        await asyncio.to_thread(go_on.wait, 20)
        return step['key']
    three(step)

    async def work():
        waits = [asyncio.create_task(background_work.done('book', key, title=key, input={}, targets=['book:same'])) for key in 'xy']
        await asyncio.to_thread(reached.wait, 20)
        await asyncio.sleep(0.3)
        for wait in waits:
            wait.cancel()
        assert all(isinstance(end, asyncio.CancelledError) for end in await asyncio.gather(*waits, return_exceptions=True))
        go_on.set()
        listed = []
        while [row['state'] for row in listed] != ['stopped', 'stopped']:
            await asyncio.sleep(0.05)
            listed = (await bg._call('GET', '', params={'workspace': 'local-admin'}))['work']
        begun = next(row for row in listed if row['key'] == ran[0][0])
        # The step that was under way is kept, and the learner can take it up again.
        assert begun['progress']['done'] == 1 and len(ran) == 1
        assert await background_work.done('book', begun['key'], title='', input={}) == {'a': 'a', 'b': 'b', 'c': 'c'}
        assert len(ran) == 3
    run(work())


def test_a_reason_that_only_the_learner_can_remove_is_told_at_once(host, provider):  # noqa: F811
    from deeptutor.services import background_work
    three(lambda _step, _work: asked(provider))
    provider.reply = lambda request: request.answer(402, b'{"error": {"message": "Insufficient Balance"}}')

    async def work():
        began = time.monotonic()
        with pytest.raises(bg.WorkEnded) as ended:
            await background_work.done('book', 'k', title='', input={})
        assert time.monotonic() - began < 10 and ended.value.code == 'model_rate_or_quota_limit'
        # Nothing is lost: after the account has been filled the learner asks again.
        provider.reply = lambda request: request.answer(200, b'{"ok": true}')
        assert await background_work.done('book', 'k', title='', input={}) == {'a': True, 'b': True, 'c': True}
    run(work())
    assert len(provider.asked) == 4


def test_work_waits_for_the_connection_that_refused(host, provider):  # noqa: F811
    three(lambda _step, _work: asked(provider))
    provider.reply = lambda request: request.answer(429, b'{"error": {"message": "Rate limit reached"}}', {'Retry-After': '2'}) \
        if len(provider.asked) == 2 else request.answer(200, b'{"ok": true}')

    async def work():
        asked = await ask()
        while (waits := await until(asked['id'], 'waiting', 'done'))['reason']['code'] == 'runner':
            await asyncio.sleep(0.05)
        assert waits['reason']['code'] == 'connection' and waits['reason']['connection'].startswith(provider.url + '#')
        assert 'sk-1' not in str(waits)
        return await until(asked['id'], 'done')
    assert run(work())['result'] == [True, True, True]
    assert len(provider.asked) == 4


def test_a_fault_is_named_and_the_rest_is_kept(host):
    async def step(step, _work):
        if step['key'] == 'b':
            raise ValueError('page 3 has no text')
        return step['key']
    three(step)

    async def work():
        return await until((await ask())['id'], 'partial', 'failed', 'done')
    seen = run(work())
    assert seen['state'] == 'partial' and seen['result'] == ['a', None, 'c']
    assert [(gap['key'], gap['failure']['name'], gap['failure']['message']) for gap in seen['missing']] == [('b', 'ValueError', 'page 3 has no text')]


def test_without_a_host_the_same_steps_run_at_once(host):
    host.kill()

    async def step(step, _work):
        return step['key']
    three(step)

    async def work():
        with pytest.raises(bg.HostAway):
            await ask()
        return await bg.work_without_list(workspace='home', key='k', kind='book', wanted_by='test')
    assert run(work()) == ['a', 'b', 'c']
