"""The way of every model request out of the backend: through the Harness Host (ADR 0100).

The provider classes build a request as before. Instead of opening a connection
to the provider, they hand it to ``integration/harness/model_relay.mjs``, which
sends it unchanged and passes the answer back unchanged. So the Host is the one
place that connects to a provider, whichever feature asks.

While the Host cannot be reached, nothing has been sent yet, and the request
takes the direct way as before.
"""
from __future__ import annotations

import asyncio
import base64
from collections.abc import AsyncIterator, Coroutine, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from functools import lru_cache
import importlib
import json
import logging
import os
from pathlib import Path
import re
import ssl
from types import ModuleType
from typing import Any
from urllib.parse import unquote

import httpx

from integration.answers_in_one_piece import as_a_stream, as_the_service_takes_it, asks_for_a_stream

log = logging.getLogger(__name__)

RELAY = 'x-deepsteam-relay'
ENVELOPE = 'x-deepsteam-envelope'
WORK = 'x-deepsteam-work'
ASKED = 'x-deepsteam-asked'
_FAILURES = {
    'connect': ('ConnectError', 'Connection failed'),
    'timeout': ('ConnectTimeout', 'Connection timed out'),
    # The words by which a certificate problem is recognized everywhere.
    'certificate': ('ConnectError', '[SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed'),
    'interrupted': ('ReadError', 'Connection reset'),
}


@dataclass
class ModelWork:
    """What the model requests of a block are for, and which connection the last one asked."""

    what: str
    priority: str
    asked: dict[str, str] = field(default_factory=dict)

    def told(self) -> dict[str, str]:
        return {'priority': self.priority, 'what': self.what}


_work: ContextVar[ModelWork | None] = ContextVar('model_work', default=None)


@contextmanager
def model_work(what: str, priority: str = 'background') -> Iterator[ModelWork]:
    """Say what the model requests inside this block are for (ADR 0104).

    ``background`` work leaves a place free for the learner's own question and
    does not ask while the provider refuses others. ``next`` is work that an open
    screen waits for. A request outside such a block counts as the learner's own.
    ``what`` is a short name in ASCII for the list of open requests.
    """
    if priority not in ('now', 'next', 'background'):
        raise ValueError(f'unknown priority: {priority}')
    work = ModelWork(what, priority)
    token = _work.set(work)
    try:
        yield work
    finally:
        _work.reset(token)


def work_here() -> ModelWork | None:
    """What the model requests made here are for. Raising its ``priority`` counts from its next request on."""
    return _work.get()


def host_address() -> str:
    return f"http://127.0.0.1:{os.environ.get('DEEPSTEAM_HARNESS_PORT') or 3796}"


def _host_token() -> str:
    from integration.harness_bridge import HarnessTransport
    return HarnessTransport(Path(__file__).resolve().parents[1]).token()


#: Requests that were cancelled and are closing their connection.
_ending: set[asyncio.Future[Any]] = set()


async def _cancelled_once(work: Coroutine[Any, Any, Any], *, to_the_end: bool = False) -> Any:
    """Run a part of a request so that Stop always reaches the provider.

    A server whose client has gone cancels a request again and again until it
    has ended. The first time the HTTP library begins to close the connection,
    and the second time breaks that off: the connection stays open, and the
    provider writes on, at the learner's cost. In a task of its own the work is
    cancelled once, or not at all when it is itself the closing.
    """
    task = asyncio.ensure_future(work)
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        if not task.done():
            _ending.add(task)
            task.add_done_callback(_ended)
            if not to_the_end:
                task.cancel()
        raise


def _ended(task: asyncio.Future[Any]) -> None:
    _ending.discard(task)
    if not task.cancelled():
        task.exception()  # Nobody waits for it any more.


class _Answer:
    """The body of an answer, whose connection closes however the reading ends."""

    def __init__(self, stream: Any):
        self._stream = stream

    async def __aiter__(self) -> AsyncIterator[bytes]:
        parts = self._stream.__aiter__()
        while True:
            try:
                part = await _cancelled_once(anext(parts))
            except StopAsyncIteration:
                return
            yield part

    async def aclose(self) -> None:
        await _cancelled_once(self._stream.aclose(), to_the_end=True)


class HostWay:
    """An httpx transport, so every SDK and every adapter uses it alike.

    ``http`` is the library of the client that it serves: some SDKs use
    ``httpx``, others its successor ``httpx2``, and neither takes the objects
    of the other.
    """
    http: ModuleType

    def __init__(self, *, verify: Any = True):
        http, self._verify = self.http, verify
        # Plain HTTP on the loopback interface; no certificates to load. A kept
        # connection could be closed by the Host just as it is used again.
        self._host = http.AsyncHTTPTransport(verify=ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT),
            trust_env=False, limits=http.Limits(max_connections=1000, max_keepalive_connections=0))
        self._direct: dict[str | None, Any] = {}

    async def handle_async_request(self, request: Any) -> Any:
        streamed = asks_for_a_stream(request)
        if streamed:
            request = as_the_service_takes_it(request, self.http)
        response = await _cancelled_once(self._send(request))
        response.stream = _answer_class(self.http)(response.stream)
        return await as_a_stream(response, self.http) if streamed else response

    async def _send(self, request: Any) -> Any:
        http = self.http
        host = http.URL(host_address())
        if request.url.host in ('127.0.0.1', 'localhost') and request.url.port == host.port:
            # The managed DeepSeek connection: the Host is the provider itself.
            if work := _work.get():
                request.headers[WORK] = json.dumps(work.told())
            return _noted(await self._without_host(request))
        try:
            token = _host_token()
        except Exception as exc:
            return await self._without_host(request, exc)
        carried = http.Request('POST', host.join('/model/v1/relay'), stream=request.stream,
            extensions={name: value for name, value in request.extensions.items() if name == 'timeout'},
            headers=[('Host', host.netloc.decode()), ('Authorization', 'Bearer ' + token),
                     (ENVELOPE, self._envelope(request)), *_length(request)])
        try:
            response = await self._host.handle_async_request(carried)
        except (http.ConnectError, http.ConnectTimeout) as exc:
            return await self._without_host(request, exc)
        state = _noted(response).headers.pop(RELAY, None)
        if state == 'answered':
            return response
        if state is None:
            # The Host itself declined: it is closing, or older than this backend.
            await response.aclose()
            return await self._without_host(request, RuntimeError(f'status {response.status_code}'))
        try:
            failure = json.loads(await response.aread())
        finally:
            await response.aclose()
        kind, text = _FAILURES.get(failure.get('kind'), _FAILURES['interrupted'])
        raise getattr(http, kind)(f"{text} ({failure.get('code')})", request=request)

    def _envelope(self, request: Any) -> str:
        from integration.model_connection import _network
        value = {'url': str(request.url), 'method': request.method,
                 'headers': [(name.decode('latin-1'), data.decode('latin-1')) for name, data in request.headers.raw],
                 'network': {**_network(str(request.url)), 'verify': self._verify is not False},
                 **({'work': work.told()} if (work := _work.get()) else {})}
        return base64.b64encode(json.dumps(value).encode()).decode()

    async def _without_host(self, request: Any, reason: Exception | None = None) -> Any:
        if reason is not None:
            log.warning('A model request left without the Host: %s', type(reason).__name__)
        from integration.model_connection import _proxy
        proxy = _proxy(str(request.url))
        if proxy not in self._direct:
            self._direct[proxy] = self.http.AsyncHTTPTransport(verify=self._verify, proxy=proxy,
                limits=self.http.Limits(max_connections=1000, max_keepalive_connections=100))
        return await self._direct[proxy].handle_async_request(request)

    async def aclose(self) -> None:
        for transport in (self._host, *self._direct.values()):
            await transport.aclose()


def _noted(response: Any) -> Any:
    asked = response.headers.pop(ASKED, None)
    if asked and (work := _work.get()):
        work.asked = {name: value for name, value in json.loads(unquote(asked)).items() if value}
    return response


def _length(request: Any):
    return [(name, request.headers[name]) for name in ('content-length', 'transfer-encoding') if name in request.headers]


@lru_cache(maxsize=None)
def _transport_class(http: ModuleType) -> type:
    return type('HostTransport', (HostWay, http.AsyncBaseTransport), {'http': http})


@lru_cache(maxsize=None)
def _answer_class(http: ModuleType) -> type:
    return type('Answer', (_Answer, http.AsyncByteStream), {})


def model_transport(*, verify: Any = True, http: ModuleType = httpx) -> Any | None:
    """The transport for a client that calls models, or ``None`` for the way as before."""
    from integration.model_connection import host_models_enabled
    return _transport_class(http)(verify=verify) if host_models_enabled() else None


def model_http_client(**kwargs: Any) -> httpx.AsyncClient:
    """``httpx.AsyncClient`` for a call to a model of any kind: text, speech, picture, search vector."""
    transport = None if 'transport' in kwargs else model_transport(verify=kwargs.get('verify', True))
    return httpx.AsyncClient(**kwargs, **({'transport': transport} if transport else {}))


async def refuse_a_web_page(response: Any) -> None:
    """A mistyped address often leads to the website of the service, which answers everything with its start page.

    The SDK passed that page on as the words of the model, and the connection test succeeded.
    """
    if response.is_success and response.headers.get('content-type', '').strip().lower().startswith('text/html'):
        from integration.model_failures import WRONG_ADDRESS
        raise ConnectionError(WRONG_ADDRESS)


async def give_a_refusal_its_status(response: Any) -> None:
    """MiniMax and GLM refuse with the status 200. The SDK then found an answer without a word in it."""
    if response.is_success and 'json' in response.headers.get('content-type', '').lower():
        from integration.model_failures import refusal_status
        await response.aread()
        try:
            status = refusal_status(response.json())
        except ValueError:
            return
        if status:
            response.status_code = status


async def in_our_own_name(request: Any) -> None:
    """Some relays let their website protection refuse everything that calls itself the SDK of OpenAI.

    Questions, which the Host sends as DeepSteam, were answered there, while books, quizzes and the
    connection test were refused with 403 and blamed on the key. A name that a provider asks for stays.
    """
    if re.match(r'(Async)?(Azure)?(OpenAI|Anthropic)/', request.headers.get('user-agent', '')):
        request.headers['user-agent'] = 'DeepSteam'


def sdk_http_client(sdk: ModuleType, *, verify: bool = True, **kwargs: Any) -> Any:
    """The HTTP client for the SDK of OpenAI or Anthropic."""
    client = sdk.DefaultAsyncHttpxClient
    kwargs = {'event_hooks': {'request': [in_our_own_name], 'response': [refuse_a_web_page, give_a_refusal_its_status]}, **kwargs}
    library = next(name for cls in client.__mro__ if (name := cls.__module__.partition('.')[0]) in ('httpx', 'httpx2'))
    transport = model_transport(verify=verify, http=importlib.import_module(library))
    if transport:
        return client(transport=transport, **kwargs)
    return client(verify=verify, **kwargs)  # nosec B501
