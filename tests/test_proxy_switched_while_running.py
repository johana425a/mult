"""A proxy that is switched on, off or to another port while DeepSteam runs (ADR 0100).

The settings of Windows are stood in for, also on Windows: nothing reads or changes the
registry of the computer. All servers are on the loopback interface, and the names that
the requests ask for exist nowhere.
"""
from __future__ import annotations

import asyncio
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os
from pathlib import Path
import sys
import threading
import time
from urllib import request as urlrequest

import httpx
import pytest

ROOT = Path(__file__).resolve().parents[1]
for folder in (ROOT / "scripts", ROOT, ROOT / "upstream" / "DeepTutor"):
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))

from integration.model_connection import _proxy
import storage_paths

PAGE = "http://pages.example.test/page"
MODEL = "https://models.example.test/v1"


class Windows:
    """What the learner has set in Windows at this moment."""

    def __init__(self):
        self.routes, self.past = {}, ""

    def switch(self, address=None):
        self.routes = {"http": address, "https": address} if address else {}


@pytest.fixture
def windows(monkeypatch):
    settings = Windows()
    for name in list(os.environ):
        if name.lower().endswith("_proxy") or name == storage_paths.PROXY_FROM_WINDOWS:
            monkeypatch.delenv(name)
    # The follower writes these. Named here, they are taken back at the end.
    for name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY", "no_proxy", storage_paths.PROXY_FROM_WINDOWS):
        monkeypatch.setenv(name, "")
        os.environ.pop(name, None)
    monkeypatch.setattr(urlrequest, "getproxies_registry", lambda: dict(settings.routes), raising=False)
    monkeypatch.setattr(urlrequest, "proxy_bypass_registry", raising=False,
                        value=lambda host: urlrequest._proxy_bypass_winreg_override(host, settings.past))
    yield settings
    os.environ.pop(storage_paths.PROXY_FROM_WINDOWS, None)
    for thread in threading.enumerate():
        if thread.name == "deepsteam-proxy":
            thread.join(10)
    urlrequest.install_opener(None)


@contextmanager
def proxy():
    class Proxy(BaseHTTPRequestHandler):
        def do_GET(self):
            self.server.asked.append(self.path)
            self.send_response(200)
            self.send_header("Content-Length", "2")
            self.end_headers()
            self.wfile.write(b"ok")

        def do_CONNECT(self):
            self.server.asked.append(self.path)
            self.send_error(502)

        def log_message(self, *_):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Proxy)
    server.asked, server.address = [], f"http://127.0.0.1:{server.server_port}"
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield server
    finally:
        server.shutdown()
        server.server_close()


def start():
    """What a program of ours gets in its environment when it is started now."""
    return storage_paths.StoragePaths(ROOT, ROOT).child_environment()


def test_a_program_started_later_gets_the_proxy_of_that_moment(windows):
    windows.switch("http://127.0.0.1:7890")
    os.environ.update(start())
    assert urlrequest.getproxies()["https"] == "http://127.0.0.1:7890"
    # The portal starts the backend again long after it was started itself.
    windows.switch("http://127.0.0.1:10809")
    assert start()["HTTPS_PROXY"] == "http://127.0.0.1:10809"
    windows.switch()
    os.environ.update(start())
    assert set(urlrequest.getproxies()) == {"no"}
    windows.switch("http://127.0.0.1:7890")
    assert start()["HTTP_PROXY"] == "http://127.0.0.1:7890"


def test_every_question_takes_the_way_of_its_moment(windows):
    os.environ.update(start())
    assert _proxy(MODEL) is None
    windows.switch("http://127.0.0.1:7890")
    assert _proxy(MODEL) == "http://127.0.0.1:7890"
    windows.switch("http://127.0.0.1:10809")
    assert _proxy(MODEL) == "http://127.0.0.1:10809"
    windows.switch()
    assert _proxy(MODEL) is None


def test_addresses_that_windows_reaches_without_the_proxy(windows):
    windows.switch("http://127.0.0.1:7890")
    windows.past = "192.168.*;*.campus.example.test;<local>"
    os.environ.update(start())
    # A model server on this computer never goes out by the proxy, whatever is set.
    for address in ("http://127.0.0.1:11434/v1", "http://localhost:1234/v1", "http://[::1]:1234/v1",
                    "http://192.168.1.20:11434/v1", "https://ai.campus.example.test/v1", "http://study-pc:11434/v1"):
        assert _proxy(address) is None, address
    for address in (MODEL, "http://10.0.0.5:8000/v1"):
        assert _proxy(address) == "http://127.0.0.1:7890", address


def test_only_a_socks_proxy_is_set(windows):
    # This is how Python tells of it. With these in the environment httpx makes no client at all.
    windows.routes = {"socks": "socks://127.0.0.1:1080", "http": "socks4://127.0.0.1:1080", "https": "socks4://127.0.0.1:1080"}
    os.environ.update(start())
    httpx.Client().close()
    assert _proxy(MODEL) == "socks5://127.0.0.1:1080"
    assert _proxy("http://127.0.0.1:11434/v1") is None


@pytest.mark.parametrize("rest", ["http://", "http://[::1", "http://:7890"])
def test_the_rest_of_an_address_counts_as_no_proxy(windows, rest):
    windows.switch(rest)
    assert start()["HTTPS_PROXY"] == ""
    os.environ.update(start())
    assert _proxy(MODEL) is None


def test_a_proxy_in_the_environment_stays_the_learners(windows, monkeypatch):
    def never(*_):
        raise AssertionError("the settings of Windows were asked")
    monkeypatch.setattr(urlrequest, "getproxies_registry", never)
    monkeypatch.setenv("HTTPS_PROXY", "http://own.example.test:8888")
    os.environ.update(start())
    storage_paths.follow_windows_proxy(every=0.01)
    assert _proxy(MODEL) == "http://own.example.test:8888"
    assert not [thread for thread in threading.enumerate() if thread.name == "deepsteam-proxy"]


def test_a_proxy_for_another_program_does_not_count(windows, monkeypatch):
    monkeypatch.setenv("npm_config_https_proxy", "http://own.example.test:8888")
    windows.switch("http://127.0.0.1:7890")
    os.environ.update(start())
    assert _proxy(MODEL) == "http://127.0.0.1:7890"


def by_httpx():
    return httpx.get(PAGE, timeout=5).content


def by_requests():
    import requests
    return requests.get(PAGE, timeout=5).content


def by_aiohttp():
    async def read():
        import aiohttp
        async with aiohttp.ClientSession(trust_env=True) as session, session.get(PAGE) as response:
            return await response.read()
    return asyncio.run(read())


def by_urlopen():
    with urlrequest.urlopen(PAGE, timeout=5) as response:
        return response.read()


@pytest.mark.parametrize("read", [by_httpx, by_requests, by_aiohttp, by_urlopen])
def test_web_pages_follow_in_the_running_program(windows, read):
    os.environ.update(start())
    storage_paths.follow_windows_proxy(every=0.01)

    def until(proxies):
        deadline = time.monotonic() + 10
        while urlrequest.getproxies_environment().get("http") != proxies or urlrequest._opener is not None:
            assert time.monotonic() < deadline
            time.sleep(0.01)

    with proxy() as first, proxy() as second:
        for server in (first, second):
            windows.switch(server.address)
            until(server.address)
            assert read() == b"ok"
            assert server.asked == [PAGE]
        windows.switch()
        until(None)
        with pytest.raises(Exception):
            read()
        assert first.asked == second.asked == [PAGE]


def test_signing_in_to_chatgpt_goes_on_with_the_proxy_of_the_moment(windows):
    from deeptutor.services.codex_auth.contracts import CodexAuthError
    from deeptutor.services.codex_auth.service import CodexOAuthService

    client = CodexOAuthService(None, None, None)._oauth
    with proxy() as first, proxy() as second:
        for server in (first, second):
            windows.switch(server.address)
            os.environ.update(start())
            with pytest.raises(CodexAuthError):
                asyncio.run(client.refresh("token"))
            assert server.asked == ["auth.openai.com:443"]


def test_the_backend_follows():
    source = (ROOT / "scripts" / "deeptutor_backend.py").read_text(encoding="utf-8")
    assert source.index("configure_environment()") < source.index("\nfollow_windows_proxy()\n") < source.index("deeptutor.api.main")
