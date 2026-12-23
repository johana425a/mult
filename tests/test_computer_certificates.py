"""The web requests of Python and of the Host trust what this computer trusts (ADR 0100)."""
from __future__ import annotations

import os
import shutil
import ssl
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
NODE = os.environ.get('DEEPSTEAM_TEST_NODE') or shutil.which('node')
needs_the_host = pytest.mark.skipif(not NODE or not (ROOT / 'integration/harness/node_modules/undici').is_dir(),
                                    reason='needs Node.js and the packages of the Host')
ASK = """
import sys
sys.path[:0] = sys.argv[2:]
from integration.computer_certificates import trust_this_computer
trust_this_computer()
import httpx, requests
for name, get in (("requests", requests.get), ("httpx", httpx.get)):
    try:
        print(name, get(sys.argv[1], timeout=20).status_code)
    except (requests.exceptions.SSLError, httpx.ConnectError):
        print(name, "refused")
"""
ASK_AS_HOST = """
const [, network, url] = process.argv;
await import(network);
console.log('host', await fetch(url).then(answer => answer.status, () => 'refused'));
"""


class Page(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header('Content-Length', '0')
        self.end_headers()

    def log_message(self, *arguments):
        pass


@pytest.fixture
def inspected(tmp_path):
    """A web page whose answers carry the certificate of the computer's own security software."""
    def openssl(*arguments):
        subprocess.run(['openssl', *map(str, arguments)], check=True, capture_output=True, cwd=tmp_path)
    openssl('req', '-x509', '-newkey', 'rsa:2048', '-nodes', '-keyout', 'root.key', '-out', 'root.pem', '-days', '2',
            '-subj', '/CN=DeepSteam test root', '-addext', 'keyUsage=critical,keyCertSign,cRLSign')
    openssl('req', '-newkey', 'rsa:2048', '-nodes', '-keyout', 'page.key', '-out', 'page.csr', '-subj', '/CN=localhost')
    (tmp_path / 'names').write_text('subjectAltName=DNS:localhost\nextendedKeyUsage=serverAuth\n', 'ascii')
    openssl('x509', '-req', '-in', 'page.csr', '-CA', 'root.pem', '-CAkey', 'root.key', '-CAcreateserial',
            '-out', 'page.pem', '-days', '2', '-extfile', 'names')
    server = ThreadingHTTPServer(('127.0.0.1', 0), Page)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(tmp_path / 'page.pem', tmp_path / 'page.key')
    server.socket = context.wrap_socket(server.socket, server_side=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    server.root = tmp_path / 'root.pem'
    yield server
    server.shutdown()
    server.server_close()


OWN_LISTS = ('SSL_CERT_FILE', 'SSL_CERT_DIR', 'REQUESTS_CA_BUNDLE', 'CURL_CA_BUNDLE', 'NODE_EXTRA_CA_CERTS', 'NODE_OPTIONS')


def ask(server, host='localhost', **trusted):
    surroundings = {name: value for name, value in os.environ.items()
                    if not name.lower().endswith('_proxy') and name not in OWN_LISTS}
    url = f'https://{host}:{server.server_port}/'
    answers = []
    for command in ([sys.executable, '-c', ASK, url, str(ROOT), *sys.path],
                    [NODE, '--input-type=module', '-e', ASK_AS_HOST, (ROOT / 'integration/harness/model_network.mjs').as_uri(), url]):
        result = subprocess.run(command, env={**surroundings, **trusted}, capture_output=True, text=True, encoding='utf-8', timeout=90)
        assert result.returncode == 0, result.stderr
        answers += result.stdout.splitlines()
    return answers


REFUSED = ['requests refused', 'httpx refused', 'host refused']
TRUSTED = ['requests 200', 'httpx 200', 'host 200']


@needs_the_host
def test_a_certificate_that_nobody_knows_is_refused(inspected):
    assert ask(inspected) == REFUSED


@needs_the_host
@pytest.mark.skipif(os.name == 'nt', reason='Windows asks its own store: see the next test')
def test_a_certificate_that_this_computer_trusts(inspected):
    trusted = {'SSL_CERT_FILE': str(inspected.root)}
    assert ask(inspected, **trusted) == TRUSTED
    assert ask(inspected, host='127.0.0.1', **trusted) == REFUSED, 'the name still has to match'


@needs_the_host
@pytest.mark.skipif(os.name != 'nt' or os.environ.get('GITHUB_ACTIONS') != 'true',
                    reason='adds a certificate to the computer: only on a throwaway Windows machine')
def test_a_certificate_in_the_windows_store(inspected):
    subprocess.run(['certutil', '-addstore', 'Root', str(inspected.root)], check=True, capture_output=True)
    try:
        assert ask(inspected) == TRUSTED
        assert ask(inspected, host='127.0.0.1') == REFUSED, 'the name still has to match'
    finally:
        subprocess.run(['certutil', '-delstore', 'Root', 'DeepSteam test root'], check=True, capture_output=True)


def test_the_app_starts_without_the_library(monkeypatch, caplog):
    from integration.computer_certificates import trust_this_computer
    monkeypatch.setitem(sys.modules, 'truststore', None)
    trust_this_computer()
    assert 'ImportError' in caplog.text or 'ModuleNotFoundError' in caplog.text
