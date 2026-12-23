"""Every model request of the backend leaves through the Harness Host, unchanged (ADR 0100)."""
from __future__ import annotations

import asyncio
import gzip
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import shutil
import socket
import socketserver
import ssl
import subprocess
import threading
import time
from types import SimpleNamespace
from urllib import request as urlrequest

import httpx
import pytest

from deeptutor.services.llm.config import LLMConfig
from deeptutor.services.llm.provider_factory import build_isolated_provider
from integration import host_transport, model_connection
from integration.model_failures import failure_details
from scripts.storage_paths import PROXY_FROM_WINDOWS

ROOT = Path(__file__).resolve().parents[1]
NODE = os.environ.get('DEEPSTEAM_TEST_NODE') or shutil.which('node')
pytestmark = pytest.mark.skipif(not NODE or not (ROOT / 'integration/harness/node_modules/undici').is_dir(),
                                reason='needs Node.js and the packages of the Host')
TOKEN = 't' * 43
#: What differs between two requests of the same client anyway.
CHANGING = {'x-session-affinity', 'host'}


class Provider(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'

    def do_GET(self):
        self.do_POST()

    def do_POST(self):
        length = int(self.headers.get('Content-Length') or 0)
        self.body = self.rfile.read(length)
        self.server.asked.append((self.command, self.path,
            {name.lower(): value for name, value in self.headers.items() if name.lower() not in CHANGING}, self.body))
        self.server.reply(self)

    def answer(self, status, data, headers=()):
        self.send_response(status)
        for name, value in {'Content-Type': 'application/json', 'Content-Length': str(len(data)), **dict(headers)}.items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(data)

    def begin(self):
        self.send_response(200)
        self.send_header('Content-Type', 'text/event-stream')
        self.send_header('Transfer-Encoding', 'chunked')
        self.end_headers()

    def part(self, text):
        data = text.encode()
        self.wfile.write(b'%x\r\n%s\r\n' % (len(data), data))
        self.wfile.flush()

    def log_message(self, *_):
        pass


@pytest.fixture
def provider():
    server = ThreadingHTTPServer(('127.0.0.1', 0), Provider)
    server.asked, server.url = [], f'http://127.0.0.1:{server.server_port}'
    server.reply = lambda request: request.answer(200, b'{"ok": true}')
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server
    server.shutdown()
    server.server_close()


@pytest.fixture
def relay(monkeypatch):
    process = subprocess.Popen([NODE, str(ROOT / 'tests/host_relay_runner.mjs'), TOKEN], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                               stderr=subprocess.STDOUT, text=True, encoding='utf-8')
    monkeypatch.setenv('DEEPSTEAM_HARNESS_PORT', process.stdout.readline().strip())
    yield process
    process.stdin.close()
    process.wait(20)


@pytest.fixture(autouse=True)
def surroundings(monkeypatch):
    for name in ('HTTP_PROXY', 'HTTPS_PROXY', 'ALL_PROXY', 'http_proxy', 'https_proxy', 'all_proxy', 'SSL_CERT_FILE'):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv(model_connection.SWITCH, '1')
    monkeypatch.setattr(host_transport, '_host_token', lambda: TOKEN)
    monkeypatch.setattr(host_transport.HostWay, 'direct', [], raising=False)
    without = host_transport.HostWay._without_host

    async def noted(self, request, reason=None):
        self.direct.append(str(request.url))
        return await without(self, request, reason)
    monkeypatch.setattr(host_transport.HostWay, '_without_host', noted)


def run(work):
    return asyncio.run(asyncio.wait_for(work, 30))


def config(provider, name, model='some-model', **more):
    base = provider.url + '/v1'
    return LLMConfig(**{'model': model, 'api_key': 'sk-1', 'base_url': base, 'effective_url': base, 'provider_name': name,
                        'binding': name, 'max_output_tokens': 9000, **more})


CHAT = b'{"id":"c","object":"chat.completion","created":1,"model":"m","choices":[{"index":0,"message":{"role":"assistant","content":"\xe7\xbb\x86\xe8\x83\x9e\xe8\x86\x9c"},"finish_reason":"stop"}],"usage":{"prompt_tokens":3,"completion_tokens":2,"total_tokens":5}}'
CLAUDE = ''.join(f'event: {event["type"]}\ndata: {json.dumps(event)}\n\n' for event in (
    {'type': 'message_start', 'message': {'id': 'm', 'type': 'message', 'role': 'assistant', 'model': 'm', 'content': [],
        'stop_reason': None, 'stop_sequence': None, 'usage': {'input_tokens': 3, 'output_tokens': 1}}},
    {'type': 'content_block_start', 'index': 0, 'content_block': {'type': 'text', 'text': ''}},
    {'type': 'content_block_delta', 'index': 0, 'delta': {'type': 'text_delta', 'text': '细胞膜'}},
    {'type': 'content_block_stop', 'index': 0},
    {'type': 'message_delta', 'delta': {'stop_reason': 'end_turn', 'stop_sequence': None}, 'usage': {'output_tokens': 2}},
    {'type': 'message_stop'})).encode()


@pytest.mark.parametrize('name,model,reply', [('custom', 'some-model', CHAT), ('openrouter', 'a/b', CHAT), ('mistral', 'mistral-large-latest', CHAT),
                                              ('anthropic', 'claude-sonnet-5-6', CLAUDE)])
def test_the_provider_cannot_tell_the_way(provider, relay, monkeypatch, name, model, reply):
    provider.reply = lambda request: request.answer(200, gzip.compress(reply),
        {'Content-Encoding': 'gzip', **({'Content-Type': 'text/event-stream'} if reply is CLAUDE else {})})

    async def ask():
        client = build_isolated_provider(config(provider, name, model, extra_headers={'X-Extra': 'mine'}))
        try:
            return await client.chat([{'role': 'system', 'content': '规则'}, {'role': 'user', 'content': '什么是细胞膜？'}], max_tokens=500)
        finally:
            await client.aclose()
    through = run(ask())
    assert host_transport.HostWay.direct == []
    monkeypatch.setenv(model_connection.SWITCH, '0')
    before = run(ask())
    assert through.content == before.content == '细胞膜' and through.usage == before.usage
    assert provider.asked[0] == provider.asked[1]
    assert provider.asked[0][2]['x-extra'] == 'mine'


def test_embeddings_speech_and_pictures_take_the_same_way(provider, relay):
    async def ask():
        async with host_transport.model_http_client(timeout=20, verify=True) as client:
            files = {'file': ('a.wav', b'\0\1' * 40000, 'audio/wav')}
            return await client.post(provider.url + '/v1/audio?x=ä&y=%2F', files=files), await client.get(provider.url + '/v1/models')
    sent, listed = run(ask())
    assert sent.json() == listed.json() == {'ok': True}
    (_, path, headers, body), (method, *_) = provider.asked
    assert path == '/v1/audio?x=%C3%A4&y=%2F' and body.count(b'\0\1') == 40000 and int(headers['content-length']) == len(body)
    assert method == 'GET' and host_transport.HostWay.direct == []


def test_every_part_arrives_when_it_is_written(provider, relay):
    go_on = threading.Event()

    def reply(request):
        request.begin()
        request.part('data: 1\n\n')
        assert go_on.wait(10)
        request.part('data: 2\n\n')
        request.wfile.write(b'0\r\n\r\n')
    provider.reply = reply

    async def ask():
        got = []
        async with host_transport.model_http_client(timeout=20) as client, client.stream('POST', provider.url, json={}) as response:
            async for text in response.aiter_text():
                got.append(text)
                go_on.set()
        return got
    assert run(ask()) == ['data: 1\n\n', 'data: 2\n\n']


def test_an_answer_that_breaks_off_is_not_a_finished_one(provider, relay):
    def reply(request):
        request.begin()
        request.part('data: 1\n\n')
        request.close_connection = True
    provider.reply = reply

    async def ask():
        async with host_transport.model_http_client(timeout=20) as client:
            await client.post(provider.url, json={})
    with pytest.raises(httpx.RemoteProtocolError) as caught:
        run(ask())
    assert failure_details(caught.value)['code'] == 'model_connection_interrupted'


@pytest.mark.parametrize('before_the_answer', [True, False])
def test_stop_reaches_the_provider(provider, relay, before_the_answer):
    began, ended = threading.Event(), threading.Event()

    def reply(request):
        if not before_the_answer:
            request.begin()
            request.part('data: 1\n\n')
        began.set()
        request.connection.settimeout(10)
        if request.connection.recv(1) == b'':
            ended.set()
        request.close_connection = True
    provider.reply = reply

    async def ask():
        async with host_transport.model_http_client(timeout=20) as client:
            task = asyncio.create_task(client.post(provider.url, json={}))
            await asyncio.to_thread(began.wait, 10)
            await asyncio.sleep(0.1)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
    run(ask())
    assert ended.wait(5)


@pytest.mark.parametrize('switch', ['1', '0'])
@pytest.mark.parametrize('before_the_answer', [True, False])
def test_stop_reaches_the_provider_however_often_it_is_pressed(provider, relay, monkeypatch, before_the_answer, switch):
    """A server cancels the work for a reader who has gone until it has ended.

    With the switch off, the gateway's own answer to the Host is cancelled so."""
    from integration.unified_model_runtime import UnifiedModelRuntime
    monkeypatch.setenv(model_connection.SWITCH, switch)
    began, ended = threading.Event(), threading.Event()

    def reply(request):
        if not before_the_answer:
            request.begin()
            request.part('data: {"id":"c","object":"chat.completion.chunk","created":1,"model":"m","choices":[{"index":0,"delta":{"content":"a"}}]}\n\n')
        began.set()
        request.connection.settimeout(10)
        if request.connection.recv(1) == b'':
            ended.set()
        request.close_connection = True
    provider.reply = reply
    writer = build_isolated_provider(config(provider, 'openai', base_url=provider.url + '/v1'))
    runtime = UnifiedModelRuntime()

    async def invoke(_lease, _body, *, on_content=None, on_reasoning=None):
        return await writer.chat_stream(messages=[{'role': 'user', 'content': 'x'}], on_content_delta=on_content)
    runtime.invoke = invoke
    runtime.authorize = lambda *_: SimpleNamespace(snapshot={'model': 'm'})

    async def read():
        answer = await runtime.completion({'stream': True}, '')
        async for _ in answer.body_iterator:
            pass

    async def ask():
        task = asyncio.create_task(read() if switch == '0' else writer.chat_stream(messages=[{'role': 'user', 'content': 'x'}]))
        await asyncio.to_thread(began.wait, 10)
        await asyncio.sleep(0.2)
        while not task.done():
            task.cancel()
            await asyncio.sleep(0)
        # While the client is still in use: closing it would close the connection, too.
        return await asyncio.to_thread(ended.wait, 5)
    assert run(ask())
    assert not host_transport._ending


def test_refusals_come_from_the_provider_with_its_own_words(provider, relay):
    provider.reply = lambda request: request.answer(429, b'{"error":{"message":"slow down"}}', {'Retry-After': '7'})

    async def ask():
        async with host_transport.model_http_client(timeout=20) as client:
            return await client.post(provider.url, json={})
    answer = run(ask())
    assert (answer.status_code, answer.headers['retry-after'], answer.json()) == (429, '7', {'error': {'message': 'slow down'}})
    assert host_transport.RELAY not in answer.headers and len(provider.asked) == 1
    provider.reply = lambda request: request.answer(401, b'{}')
    assert run(ask()).status_code == 401 and host_transport.HostWay.direct == []


def test_a_provider_that_cannot_be_reached(relay, tmp_path, monkeypatch):
    async def ask(url, timeout=20):
        async with host_transport.model_http_client(timeout=timeout) as client:
            await client.post(url, json={'secret': 'question'}, headers={'Authorization': 'Bearer sk-secret'})
    with pytest.raises(httpx.ConnectError, match='ECONNREFUSED') as caught:
        run(ask('http://127.0.0.1:9/v1'))
    assert failure_details(caught.value)['code'] == 'model_connection_interrupted'

    # A certificate that nobody has signed.
    subprocess.run(['openssl', 'req', '-x509', '-newkey', 'rsa:2048', '-nodes', '-keyout', tmp_path / 'key', '-out', tmp_path / 'cert', '-days', '2',
                    '-subj', '/CN=localhost', '-addext', 'subjectAltName=DNS:localhost'], check=True, capture_output=True)
    server = ThreadingHTTPServer(('127.0.0.1', 0), Provider)
    server.asked, server.reply = [], lambda request: request.answer(200, b'{}')
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(tmp_path / 'cert', tmp_path / 'key')
    server.socket = context.wrap_socket(server.socket, server_side=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f'https://localhost:{server.server_port}/v1'
    with pytest.raises(httpx.ConnectError) as caught:
        run(ask(url))
    assert failure_details(caught.value)['code'] == 'model_tls_failed' and not server.asked
    monkeypatch.setenv('SSL_CERT_FILE', str(tmp_path / 'cert'))
    run(ask(url))
    assert len(server.asked) == 1
    server.shutdown()
    server.server_close()
    relay.stdin.close()
    relay.wait(10)
    assert 'secret' not in relay.stdout.read()


def test_the_caller_keeps_the_time(provider, relay):
    provider.reply = lambda request: (time.sleep(1.5), request.answer(200, b'{}'))

    async def ask():
        async with host_transport.model_http_client(timeout=0.5) as client:
            await client.post(provider.url, json={})
    with pytest.raises(httpx.ReadTimeout):
        run(ask())
    assert len(provider.asked) == 1


def test_the_proxy_of_the_computer_is_used(provider, relay, monkeypatch):
    monkeypatch.setenv('HTTP_PROXY', provider.url)
    tunnels = []

    def tunnel(request):
        tunnels.append(request.path)
        request.answer(502, b'')
    monkeypatch.setattr(Provider, 'do_CONNECT', tunnel, raising=False)

    async def ask():
        async with host_transport.model_http_client(timeout=10) as client:
            return await client.get('http://models.example.test/v1/models')
    try:
        run(ask())
    except httpx.HTTPError:
        pass
    # By a tunnel or by asking the proxy for the page: never past it.
    assert tunnels == ['models.example.test:80'] or [path for _, path, *_ in provider.asked] == ['http://models.example.test/v1/models']
    assert host_transport.HostWay.direct == []


@pytest.fixture
def windows(monkeypatch):
    """The proxy that the settings of Windows name, changed by the test while the Host runs."""
    routes = {}
    monkeypatch.setattr(urlrequest, 'getproxies_registry', lambda: dict(routes), raising=False)
    monkeypatch.setattr(urlrequest, 'proxy_bypass_registry', lambda host: False, raising=False)
    monkeypatch.setenv(PROXY_FROM_WINDOWS, '1')
    return routes


async def models_of_a_far_service():
    async with host_transport.model_http_client(timeout=10) as client:
        return (await client.get('http://models.example.test/v1/models')).json()


def test_a_proxy_switched_on_after_the_start_is_used_at_once(provider, relay, windows, monkeypatch):
    def tunnel(request):
        request.send_response(200)
        request.end_headers()
    monkeypatch.setattr(Provider, 'do_CONNECT', tunnel, raising=False)
    with pytest.raises(httpx.HTTPError):
        run(models_of_a_far_service())
    windows['http'] = provider.url
    assert run(models_of_a_far_service()) == {'ok': True}
    windows.clear()
    with pytest.raises(httpx.HTTPError):
        run(models_of_a_far_service())
    assert host_transport.HostWay.direct == []


def test_the_socks_proxy_of_windows_is_used(provider, relay, windows):
    asked = []

    class Socks(socketserver.StreamRequestHandler):
        def handle(self):
            self.rfile.read(self.rfile.read(2)[1])
            self.wfile.write(b'\x05\x00')
            assert self.rfile.read(4) == b'\x05\x01\x00\x03'
            asked.append((self.rfile.read(self.rfile.read(1)[0]), self.rfile.read(2)))
            self.wfile.write(b'\x05\x00\x00\x01' + bytes(6))
            with socket.create_connection(('127.0.0.1', provider.server_port)) as way:
                threading.Thread(target=self.back, args=(way,), daemon=True).start()
                while data := self.connection.recv(65536):
                    way.sendall(data)

        def back(self, way):
            while data := way.recv(65536):
                self.connection.sendall(data)

    with socketserver.ThreadingTCPServer(('127.0.0.1', 0), Socks) as server:
        server.daemon_threads = True
        threading.Thread(target=server.serve_forever, daemon=True).start()
        windows['http'] = f'socks4://127.0.0.1:{server.server_address[1]}'
        assert run(models_of_a_far_service()) == {'ok': True}
        server.shutdown()
    assert asked == [(b'models.example.test', (80).to_bytes(2, 'big'))]


@pytest.mark.parametrize('trouble', ['gone', 'refuses', 'no token'])
def test_without_the_host_a_request_takes_the_direct_way_once(provider, relay, monkeypatch, trouble):
    if trouble == 'gone':
        monkeypatch.setenv('DEEPSTEAM_HARNESS_PORT', '9')
    elif trouble == 'refuses':
        monkeypatch.setattr(host_transport, '_host_token', lambda: 'x' * 43)
    else:
        def missing():
            raise RuntimeError('The desktop model service has not started.')
        monkeypatch.setattr(host_transport, '_host_token', missing)

    async def ask():
        async with host_transport.model_http_client(timeout=20) as client:
            return await client.post(provider.url + '/v1', json={'a': 1})
    assert run(ask()).json() == {'ok': True}
    assert [body for *_, body in provider.asked] == [b'{"a":1}'] and len(host_transport.HostWay.direct) == 1


def test_the_managed_connection_is_not_sent_in_a_circle(provider, monkeypatch):
    monkeypatch.setenv('DEEPSTEAM_HARNESS_PORT', str(provider.server_port))

    async def ask():
        async with host_transport.model_http_client(timeout=20) as client:
            await client.post(provider.url + '/v1/chat/completions', json={})
    run(ask())
    assert [path for _, path, *_ in provider.asked] == ['/v1/chat/completions']


def test_the_way_from_before_is_a_choice(monkeypatch):
    monkeypatch.delenv(model_connection.SWITCH)
    assert host_transport.model_transport() is not None
    monkeypatch.setenv(model_connection.SWITCH, '0')
    assert host_transport.model_transport() is None


def test_work_behind_the_screen_waits_while_the_provider_refuses_and_the_learner_does_not(provider, relay):
    """ADR 0104: what a request is for reaches the Host, also through a task of its own."""
    from deeptutor.services.model_selection.tasks import TaskKind, task_llm_scope
    limited = lambda request: request.answer(429, b'{"error": {"message": "Rate limit reached"}}', {'Retry-After': '30'})

    async def ask(client):
        return await client.post(provider.url + '/v1/chat/completions', headers={'Authorization': 'Bearer sk-1'}, json={'model': 'm'})

    async def work():
        async with host_transport.model_http_client() as client:
            provider.reply = limited
            assert (await ask(client)).status_code == 429
            with task_llm_scope(TaskKind.CHAT_ASK_HINT):
                refused = await asyncio.create_task(ask(client))
            assert refused.status_code == 429 and 0 < int(refused.headers['retry-after']) <= 30
            assert failure_details(httpx.HTTPStatusError('429 Rate limit reached', request=refused.request, response=refused))['again'] == 'later'
            # A book reads these words. Taken for an empty account they stopped it.
            assert failure_details(RuntimeError(f'Error: HTTP 429: {refused.text}'))['again'] == 'later'
            assert len(provider.asked) == 1
            provider.reply = lambda request: request.answer(200, CHAT)
            assert (await ask(client)).status_code == 200
            # A job that the learner clicked for is the learner's own.
            with task_llm_scope(TaskKind.READING_TRANSLATION):
                assert (await ask(client)).status_code == 200
            assert len(provider.asked) == 3
    run(work())


def test_the_hosts_own_provider_learns_what_a_request_is_for(provider, monkeypatch):
    monkeypatch.setenv('DEEPSTEAM_HARNESS_PORT', provider.url.rsplit(':', 1)[1])

    async def work():
        async with host_transport.model_http_client() as client:
            with host_transport.model_work('memory'):
                await client.post(provider.url + '/v1/chat/completions', json={})
            await client.post(provider.url + '/v1/chat/completions', json={})
    run(work())
    assert [json.loads(headers.get('x-deepsteam-work', 'null')) for _, _, headers, _ in provider.asked] == [
        {'priority': 'background', 'what': 'memory'}, None]
