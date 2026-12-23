"""Answers of the backend's own model requests that do not come as the stream that was asked for.

The backend asks for every answer as a stream (ADR 0100): the web servers in
front of many services close a request on which nothing was sent for 60 to 100
seconds, and a model can think longer than that. Three kinds of services give
something else than a proper stream, and the libraries of OpenAI and Anthropic
read none of them:

- one that refuses to stream a model, as OpenAI does for accounts that have not
  proved who they are. The request goes again with ``IN_ONE_PIECE`` (ADR 0057).
- one that ignores the wish and sends the whole answer.
- one that leaves out the empty line between two events.

``integration/harness/model_answers.mjs`` reads the same three for the Host.
"""
from __future__ import annotations

from collections.abc import AsyncIterator, Iterator
import json
import re
from typing import Any

#: Header of a request whose answer the service only gives as a whole. It never leaves the computer.
IN_ONE_PIECE = 'x-deepsteam-in-one-piece'
#: A quotation mark inside a text of the request has a backslash before it.
_STREAM = re.compile(rb'[{,]\s*"stream"\s*:\s*true')


def asks_for_a_stream(request: Any) -> bool:
    if request.method != 'POST' or 'json' not in request.headers.get('content-type', ''):
        return False
    try:
        return bool(_STREAM.search(request.content))
    except Exception:  # A body that is sent piece by piece, such as an upload.
        return False


def as_the_service_takes_it(request: Any, http: Any) -> Any:
    """The same request, for the whole answer when the service gives no stream of it."""
    if not request.headers.pop(IN_ONE_PIECE, None):
        return request
    body = json.loads(request.content)
    body.pop('stream_options', None)
    headers = [(name, value) for name, value in request.headers.items() if name.lower() not in ('content-length', 'accept')]
    return http.Request(request.method, request.url, headers=headers, extensions=request.extensions,
                        content=json.dumps({**body, 'stream': False}, ensure_ascii=False).encode())


async def as_a_stream(response: Any, http: Any) -> Any:
    """*response*, whose reader expects a stream of events."""
    kind = response.headers.get('content-type', '').lower()
    if response.status_code != 200 or 'json' not in kind:
        if 'event-stream' in kind and not response.headers.get('content-encoding'):
            response.stream = type('Events', (_Events, http.AsyncByteStream), {})(response.stream)
        return response
    content = await response.aread()
    try:
        events = list(_events(json.loads(content)))
    except (ValueError, TypeError, AttributeError):
        events = []
    headers = [(name, value) for name, value in response.headers.items()
               if name.lower() not in ('content-length', 'content-encoding', 'transfer-encoding') and (not events or name.lower() != 'content-type')]
    if events:  # Anything else may be a refusal with the status 200.
        headers.append(('content-type', 'text/event-stream'))
        content = b''.join(b'data: ' + json.dumps(event).encode() + b'\n\n' for event in events) + b'data: [DONE]\n\n'
    return http.Response(200, headers=headers, content=content, extensions=response.extensions)


def _events(answer: Any) -> Iterator[dict[str, Any]]:
    if answer.get('object') == 'response' and isinstance(answer.get('output'), list):
        yield from _response_events(answer)
    elif answer.get('choices'):
        choices = []
        for choice in answer['choices']:
            message = choice.get('delta') or choice.get('message') or {}
            calls = [{'index': index, **call} for index, call in enumerate(message.get('tool_calls') or [])]
            choices.append({**{name: value for name, value in choice.items() if name != 'message'},
                            'delta': {**message, 'tool_calls': calls or None}})
        yield {**answer, 'object': 'chat.completion.chunk', 'choices': choices}


def _response_events(answer: dict[str, Any]) -> Iterator[dict[str, Any]]:
    for place, item in enumerate(answer['output']):
        where = {'item_id': item.get('id'), 'output_index': place}
        for kind, parts in (('reasoning_summary_text', item.get('summary')), ('output_text', item.get('content'))):
            for part in parts or []:
                if isinstance(part, dict) and part.get('text'):
                    kind = 'reasoning_text' if part.get('type') == 'reasoning_text' else kind
                    yield {'type': f'response.{kind}.delta', **where, 'delta': part['text']}
                    for annotation in part.get('annotations') or []:
                        yield {'type': 'response.output_text.annotation.added', **where, 'annotation': annotation}
        yield {'type': 'response.output_item.done', 'output_index': place, 'item': item}
    status = answer.get('status')
    yield {'type': f"response.{status if status in ('incomplete', 'failed') else 'completed'}", 'response': answer}


def _whole(line: bytes) -> bool:
    data = line[5:].strip()
    if data == b'[DONE]':
        return True
    try:
        json.loads(data)
    except ValueError:
        return False
    return True


class _Events:
    """The lines of a stream, with an empty one between two events that stand on neighbouring lines."""

    def __init__(self, stream: Any):
        self._stream = stream

    async def __aiter__(self) -> AsyncIterator[bytes]:
        rest, before = b'', b''
        async for part in self._stream:
            rest += part
            if b'\n' not in rest:
                if b'\r' in rest[:-1]:  # Lines that end another way are left to the library.
                    yield rest
                    rest = b''
                continue
            *lines, rest = rest.split(b'\n')
            ready = []
            for line in lines:
                if line.startswith(b'data:') and before.startswith(b'data:') and _whole(before):
                    ready.append(b'')
                ready.append(line)
                before = line
            yield b'\n'.join(ready) + b'\n'
        if rest:
            yield (b'\n' if rest.startswith(b'data:') and before.startswith(b'data:') and _whole(before) else b'') + rest

    async def aclose(self) -> None:
        await self._stream.aclose()
