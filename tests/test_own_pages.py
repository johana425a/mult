"""No website reaches the learner's work through the browser (ADR 0017)."""
import ast
from pathlib import Path
import sys
from unittest import mock

import pytest

ROOT = Path(__file__).resolve().parents[1]
for path in (str(ROOT), str(ROOT / 'upstream' / 'DeepTutor')):
    if path not in sys.path:
        sys.path.insert(0, path)

from fastapi import FastAPI, WebSocket
from fastapi.middleware.cors import CORSMiddleware
from starlette.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from integration import own_pages

HERE = 'http://127.0.0.1:8011'
SOCKET = 'ws://127.0.0.1:8011/ws'


@pytest.fixture
def backend():
    """A service that lets every origin in, as DeepTutor's own does without a sign-in."""
    app, reached = FastAPI(), []
    app.add_middleware(CORSMiddleware, allow_origin_regex=r'https?://.*', allow_credentials=True,
                       allow_methods=['*'], allow_headers=['*'])

    @app.api_route('/notes', methods=['GET', 'POST', 'DELETE'])
    async def notes():
        reached.append('notes')
        return ['mine']

    @app.websocket('/ws')
    async def socket(ws: WebSocket):
        reached.append('ws')
        await ws.accept()
        await ws.send_text('hello')

    with mock.patch.object(own_pages, '_in_force', False):
        own_pages.install(app)
        assert own_pages.in_force()
        yield TestClient(app, base_url=HERE), reached


WEBSITES = [
    {'origin': 'https://example.com'},
    {'origin': 'http://127.0.0.1.example.com:3792'},
    {'origin': 'https://127.0.0.1:3792'},
    {'origin': 'http://127.0.0.1:5173'},
    {'origin': 'null'},  # a frame without an origin of its own
    # Its own name points to 127.0.0.1, asked directly and through the page server.
    {'host': 'example.com:8011'},
    {'host': '127.0.0.1.example.com'},
    {'x-deeptutor-frontend-host': 'example.com:3792'},
    {'x-deeptutor-frontend-host': 'example.com:3792', 'origin': 'http://127.0.0.1:3792'},
]
OWN = [
    {},  # a program, or a picture on a page
    {'host': 'localhost:8011'},
    {'host': '127.0.0.1'},
    {'origin': 'http://127.0.0.1:3792', 'x-deeptutor-frontend-host': '127.0.0.1:3792'},
    {'origin': 'http://localhost:3792', 'x-deeptutor-frontend-host': 'LocalHost:3792'},
    {'origin': 'http://127.0.0.1:3791'},
]


@pytest.mark.parametrize('headers', WEBSITES)
def test_a_website_reads_nothing_changes_nothing_and_opens_no_socket(backend, headers):
    client, reached = backend
    for method in ('GET', 'POST', 'DELETE'):
        answer = client.request(method, '/notes', headers=headers)
        assert answer.status_code == 403 and answer.json()['code'] == 'foreign_page'
        assert 'access-control-allow-origin' not in answer.headers
    asked = client.options('/notes', headers={**headers, 'access-control-request-method': 'DELETE'})
    assert asked.status_code == 403 and 'access-control-allow-origin' not in asked.headers
    with pytest.raises(WebSocketDisconnect) as refused, client.websocket_connect(SOCKET, headers=headers):
        pass
    assert refused.value.code == 1008
    assert reached == []


@pytest.mark.parametrize('headers', OWN)
def test_the_apps_pages_and_programs_go_on_as_before(backend, headers):
    client, _ = backend
    for method in ('GET', 'POST', 'DELETE'):
        assert client.request(method, '/notes', headers=headers).json() == ['mine']
    with client.websocket_connect(SOCKET, headers=headers) as ws:
        assert ws.receive_text() == 'hello'


def test_the_window_asks_with_the_address_of_its_page():
    # deepsteam://app is a name inside the window: desktop/transport.cjs sends the service's own.
    transport = (ROOT / 'desktop' / 'transport.cjs').read_text('utf-8')
    assert "app: 3792, portal: 3791, classroom: 3793" in transport
    assert "headers.set('origin', internalOrigin(origin))" in transport
    assert "origin: 'http://127.0.0.1:3792'" in transport


def test_the_backend_that_the_program_starts_is_behind_it():
    tree = ast.parse((ROOT / 'scripts' / 'deeptutor_backend.py').read_text('utf-8'))
    called = [ast.unparse(node) for node in ast.walk(tree) if isinstance(node, ast.Call)]
    assert 'answer_own_pages_only(app)' in called
    assert any(call.startswith("uvicorn.run(app, host='127.0.0.1', port=8011") for call in called)


def test_the_settings_say_who_is_answered():
    with mock.patch('deeptutor.services.config.load_config_with_main', return_value={}):
        from deeptutor.api.routers import settings
    for in_force, mode, remote in ((True, 'own_pages', False), (False, 'permissive', True)):
        with mock.patch.object(own_pages, '_in_force', in_force):
            told = settings._network_settings_payload()['effective']
        assert (told['cors_mode'], told['allow_remote_http_origins']) == (mode, remote)
