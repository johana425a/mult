"""Local integration test. Run as a standalone process: python tests/harness_direct_models_smoke.py

The real DeepTutor WebSocket, the portal and the Harness Host, with a provider
on this computer that speaks like OpenAI. It asks the same things over the way
as before and over the Host (ADR 0100): a chat with a file, a second question,
a feature that asks the model itself, and Stop. The provider must see the same
requests, and get its thoughts back as thoughts (ADR 0093).
"""
import asyncio
from contextlib import asynccontextmanager, suppress
import json
import os
from pathlib import Path
import secrets
import shutil
import subprocess
import sys
import tempfile
from types import SimpleNamespace

# The bundled Python knows neither the folder of a script nor PYTHONPATH.
sys.path[:0] = [str(Path(__file__).resolve().parent)]
from harness_chat_smoke import ROOT, port, serve  # noqa: E402

KEY = 'sk-fixture-direct-models-731'
ANSWER = 'The file says 细胞膜.'


class Provider:
    """Writes down what it was asked, and through whom, and answers with a script."""

    def __init__(self):
        self.asked, self.stopped = [], asyncio.Event()

    async def __call__(self, scope, receive, send):
        if scope['type'] != 'http':
            return
        raw, more = b'', True
        while more:
            part = await receive()
            raw, more = raw + part.get('body', b''), part.get('more_body', False)
        headers = {name.decode(): value.decode() for name, value in scope['headers']}
        body = json.loads(raw or b'{}')
        text = json.dumps(body.get('messages'), ensure_ascii=False)
        self.asked.append({'path': scope['path'], 'key': headers.get('authorization'), 'body': body})

        async def begin(kind=b'text/event-stream'):
            await send({'type': 'http.response.start', 'status': 200, 'headers': [(b'content-type', kind)]})

        async def piece(value, last=False):
            await send({'type': 'http.response.body', 'body': value.encode(), 'more_body': not last})

        def chunk(delta, finish=None, **rest):
            return 'data: ' + json.dumps({'id': 'c', 'object': 'chat.completion.chunk', 'created': 1, 'model': body['model'],
                'choices': [{'index': 0, 'delta': delta, 'finish_reason': finish}], **rest}, ensure_ascii=False) + '\n\n'
        usage = {'prompt_tokens': 11, 'completion_tokens': 8, 'total_tokens': 19}
        if not body.get('stream'):
            await begin(b'application/json')
            return await piece(json.dumps({'id': 'c', 'object': 'chat.completion', 'created': 1, 'model': body['model'], 'usage': usage,
                'choices': [{'index': 0, 'message': {'role': 'assistant', 'content': ANSWER}, 'finish_reason': 'stop'}]}), last=True)
        await begin()
        if 'never ends' in text:
            await piece(chunk({'role': 'assistant', 'content': 'Slowly '}))
            while (await receive())['type'] != 'http.disconnect':
                pass
            self.stopped.set()
            return
        await piece(chunk({'role': 'assistant', 'reasoning_content': 'THOUGHT_731'}))
        tools = {tool['function']['name'] for tool in body.get('tools') or []}
        if 'read' in tools and 'FIXTURE_FILE_731' not in text:
            await piece(chunk({'role': 'assistant', 'tool_calls': [{'index': 0, 'id': 'call_1', 'type': 'function',
                'function': {'name': 'read', 'arguments': json.dumps({'file_path': self.file})}}]}))
            await piece(chunk({}, 'tool_calls', usage=usage) + 'data: [DONE]\n\n', last=True)
            return
        await piece(chunk({'role': 'assistant', 'content': ANSWER[:14]}))
        await piece(chunk({'content': ANSWER[14:]}) + chunk({}, 'stop', usage=usage) + 'data: [DONE]\n\n', last=True)


def shape(request):
    """A request without what is new in every conversation."""
    body = request['body']
    return {'path': request['path'], 'key': request['key'], 'roles': [message['role'] for message in body['messages']],
            'tools': sorted(tool['function']['name'] for tool in body.get('tools') or []),
            **{name: value for name, value in body.items() if name not in ('messages', 'tools')}}


async def listed_work():
    """A piece of work behind the screens, taken from the list of the real Host (ADR 0104)."""
    from deeptutor.services.llm import complete
    from integration import background_work as bg

    async def steps(_work):
        return [{'key': 'ask'}]

    async def run(_step, _work):
        return await complete('翻译：cell membrane', system_prompt='Translate.', max_retries=0)

    async def product(work):
        said = await work.result('ask')
        return said and {'said': said}
    bg.define_work('fixture', bg.Kind(steps, run, product))
    asked = await bg.request_work(workspace='fixture', key='one', kind='fixture', wanted_by='test')
    async with asyncio.timeout(20):
        while (seen := await bg.seen_work(asked['id'], 'fixture'))['state'] in ('queued', 'running', 'waiting'):
            await asyncio.sleep(.05)
    assert seen['state'] == 'done', seen
    return seen['result']


def settle(folder, direct=True):
    """DeepTutor with its data in *folder*, as the app starts it. Returns its default workspace."""
    os.environ['DEEPSTEAM_HOST_MODELS'] = '1' if direct else '0'
    os.environ['DEEPSTEAM_STATE_ROOT'] = str(folder)
    sys.path[:0] = [str(ROOT / 'runtime/deeptutor-packages'), str(ROOT / 'upstream/DeepTutor'), str(ROOT), str(ROOT / 'scripts')]
    import deeptutor_runtime as dt
    from storage_paths import StoragePaths
    isolated = StoragePaths(ROOT, folder, True)
    dt.STORAGE, dt.HOME, dt.CONTENT, dt.LOGS = isolated, isolated.deeptutor_home, isolated.deeptutor_content, isolated.logs
    dt.configure_environment()
    os.environ['EDUAGENT_DATA'] = str(isolated.data)
    dt.initialize()
    from initialize_deepsteam import initialize
    return dt, initialize()['workspace_id']


def choose_model(url):
    """The provider of the test is the model of the settings."""
    from deeptutor.services.config import get_model_catalog_service

    def prepare(catalog):
        llm = catalog['services']['llm']
        llm.pop('selection_required', None)
        llm.update(active_profile_id='fixture', active_model_id='fixture', profiles=[{
            'id': 'fixture', 'binding': 'custom', 'api_format': 'openai_chat', 'name': 'Fixture', 'api_key': KEY,
            'base_url': url, 'models': [{'id': 'fixture', 'model': 'fixture-model', 'name': 'Fixture',
                'context_window': '128000', 'capabilities': {'tools': True, 'vision': False}}]}])
    get_model_catalog_service().update(prepare)


def begin_host(folder, number, portal):
    """The real Host in a process of its own, with its log in *folder*."""
    profile = folder / 'runtime/harness-state/profile'
    profile.mkdir(parents=True, exist_ok=True)
    token = profile.parent / 'control-token'
    if not token.is_file():
        token.write_text(secrets.token_urlsafe(48), 'ascii')
    os.environ['DEEPSTEAM_HARNESS_PORT'] = str(number)
    env = {k: v for k, v in os.environ.items() if not any(item in k.upper() for item in ('API_KEY', 'SECRET', 'PASSWORD', 'TOKEN', 'NODE_OPTIONS'))}
    env.update(DEEPSTEAM_HARNESS_PYTHON=sys.executable, DEEPSTEAM_HARNESS_PROFILE=str(profile), DEEPSTEAM_HARNESS_TOKEN_FILE=str(token),
               DSH_HOME=str(profile), DEEPSTEAM_PORTAL_ORIGIN=portal)
    bundled = ROOT / 'runtime/node/node.exe'
    entry = next(path for path in (ROOT / 'integration/harness/sidecar.mjs', ROOT / 'runtime/harness/sidecar.mjs')
                 if (path.parent / 'node_modules').is_dir())
    with (folder / 'host.log').open('ab') as output:
        return subprocess.Popen([str(bundled) if bundled.is_file() else shutil.which('node'), str(entry)], env=env, cwd=folder,
                                stdout=output, stderr=output, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))


@asynccontextmanager
async def chain(folder, direct, provider):
    """The whole app without its page: the real backend, the portal and the Host, and *provider* as its model."""
    import httpx
    import websockets
    dt, workspace = settle(folder, direct)
    (dt.CONTENT / 'fixture.txt').write_text('FIXTURE_FILE_731', encoding='utf8')
    # The backend's own address is fixed (its model leases name it), so nothing else may listen there.
    host, portal, native, model = port(), port(), 8011, port()
    os.environ['DEEPSTEAM_HARNESS_PORT'] = str(host)
    from integration import harness_bridge, harness_execution, host_transport
    harness_bridge.GATEWAY = f'http://127.0.0.1:{host}'
    harness_execution.PORTAL = f'http://127.0.0.1:{portal}'
    os.environ['DEEPSTEAM_HARNESS_ORIGIN'] = harness_bridge.GATEWAY
    from integration.deeptutor_shared_provider import install_routes
    from deeptutor.api.main import app
    import portal.app as gateway
    gateway.harness_bridge().transport.dt_url = f'http://127.0.0.1:{native}'
    install_routes(app)
    provider.file = str(dt.CONTENT / 'fixture.txt')
    without_host = []
    leave = host_transport.HostWay._without_host

    async def noted(self, request, reason=None):
        without_host.append(str(request.url))
        return await leave(self, request, reason)
    host_transport.HostWay._without_host = noted
    # Which way a request took: through a lease of the backend, or relayed by the Host.
    way = {'backend': 0, 'relayed': 0}
    relay = host_transport.HostWay.handle_async_request

    async def relayed(self, request):
        way['relayed'] += 1
        return await relay(self, request)
    host_transport.HostWay.handle_async_request = relayed

    async def backend(scope, receive, send):
        way['backend'] += scope['type'] == 'http' and scope['path'].endswith('/internal/model/v1/chat/completions')
        await app(scope, receive, send)

    choose_model(f'http://127.0.0.1:{model}/v1')
    node, log = begin_host(folder, host, harness_execution.PORTAL), folder / 'host.log'
    try:
        async with httpx.AsyncClient(trust_env=False) as client, asyncio.timeout(60):
            while True:
                if node.poll() is not None:
                    raise RuntimeError('The Host ended: ' + log.read_text('utf8')[-2000:])
                with suppress(httpx.ConnectError):
                    if (await client.get(harness_bridge.GATEWAY + '/health')).status_code == 200:
                        break
                await asyncio.sleep(.1)
        async with serve(provider, model), serve(backend, native), serve(gateway.app, portal):
            async with websockets.connect(f'ws://127.0.0.1:{native}/ws?dt_workspace={workspace}', proxy=None,
                                          max_size=8 * 1024 * 1024, ping_timeout=60) as ws:
                async def ask(text, **more):
                    await ws.send(json.dumps({'protocol_version': '2.0', 'type': 'start_turn', 'capability': 'chat', 'workspace_id': workspace, 'content': text,
                        'language': 'en', 'tools': [], 'llm_selection': {'profile_id': 'fixture', 'model_id': 'fixture'}, **more}))

                async def stop(turn_id):
                    await ws.send(json.dumps({'protocol_version': '2.0', 'type': 'cancel_turn', 'turn_id': turn_id, 'command_id': 'stop'}))

                async def hear():
                    return json.loads(await ws.recv())
                yield SimpleNamespace(ask=ask, stop=stop, hear=hear, workspace=workspace, url=f'http://127.0.0.1:{model}',
                                      log=lambda: log.read_text('utf8', 'replace'), way=way, without_host=without_host)
        assert KEY not in log.read_text('utf8', 'replace')
    finally:
        if node.poll() is None:
            node.terminate()
            node.wait(10)


async def exercise(folder, direct):
    provider, result = Provider(), {}
    async with chain(folder, direct, provider) as app:
        conversation = []

        async def turn(text, stop=False, session=None):
            before = len(provider.asked)
            await app.ask(text, session_id=session)
            answer, stopping = '', False
            async with asyncio.timeout(60):
                while True:
                    event = await app.hear()
                    if event['type'] in ('protocol_error', 'error') and not stop:
                        raise AssertionError(str(event)[:600] + app.log()[-1500:])
                    if event['type'] == 'content':
                        answer += event.get('content') or ''
                        if stop and not stopping:
                            await app.stop(event['turn_id'])
                            stopping = True
                    if event['type'] == 'done':
                        conversation.append(event['session_id'])
                        return answer, event['metadata'], [shape(item) for item in provider.asked[before:]]
        answer, meta, asked = await turn('Please read the file fixture.txt')
        assert meta['status'] == 'completed' and answer.count(ANSWER) == 1, (answer, meta)
        result['chat'], result['usage'] = asked, (meta.get('usage_summary') or {}).get('total_tokens')
        # Every turn has a connection of its own, and yet the model is the same.
        answer, meta, asked = await turn('What else does it say?', session=conversation[0])
        assert meta['status'] == 'completed' and answer == ANSWER, (answer, meta)
        result['second question'] = asked
        earlier = [item for item in provider.asked[-1]['body']['messages'] if item['role'] == 'assistant']
        assert len(earlier) == 2 and all(item['reasoning_content'] == 'THOUGHT_731' for item in earlier), earlier
        assert 'THOUGHT_731' not in json.dumps([item.get('content') for item in earlier]), earlier
        _, meta, _ = await turn('This answer never ends', stop=True)
        assert meta['status'] == 'cancelled', meta
        await asyncio.wait_for(provider.stopped.wait(), 10)
        from deeptutor.services.llm import complete
        before = len(provider.asked)
        assert await complete('翻译：cell membrane', system_prompt='Translate.', max_retries=0) == ANSWER
        result['feature'] = [shape(item) for item in provider.asked[before:]]
        assert app.without_host == [], app.without_host
        if direct:
            assert await listed_work() == {'said': ANSWER}
        # Two requests of the first question, one of the second and the stopped one, then the feature's and the listed work's.
        assert app.way == ({'backend': 0, 'relayed': 2} if direct else {'backend': 4, 'relayed': 0}), app.way
    return result


if __name__ == '__main__':
    if len(sys.argv) > 1:
        with tempfile.TemporaryDirectory(prefix='ds-direct-', ignore_cleanup_errors=True) as tmp:
            os.chdir(tmp)
            try:
                value = asyncio.run(exercise(Path(tmp).resolve(), sys.argv[1] == 'host'))
            finally:
                os.chdir(ROOT)
        Path(sys.argv[2]).write_text(json.dumps(value, ensure_ascii=False), encoding='utf8')
    else:
        # Each way in a process of its own, because the settings are read once,
        # and one after the other, because the backend's port is fixed.
        with tempfile.TemporaryDirectory() as tmp:
            files = {way: Path(tmp) / way for way in ('before', 'host')}
            for way, path in files.items():
                subprocess.run([sys.executable, __file__, way, str(path)], check=True, timeout=240)
            before, host = (json.loads(path.read_text('utf8')) for path in files.values())
        for name in before:
            assert before[name] == host[name], (name, before[name], host[name])
        print('PASS - the same requests over both ways:', {name: len(value) if isinstance(value, list) else value for name, value in host.items()})
