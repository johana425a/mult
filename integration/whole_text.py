"""Keep characters outside the basic plane whole (ADR 0078).

JavaScript counts an emoji or a mathematical letter such as 𝑥 as two units. A
page, the Host or a model service that cuts a text by units can send one half of
such a character. JSON can carry the half, UTF-8 cannot: storing the text or
sending it on fails, and with it the learner's question or the whole answer.
"""
from __future__ import annotations

import json
import re

UNKNOWN = '\ufffd'
_LONE = re.compile('[\ud800-\udfff]')
_ESCAPES = (r'\\(?:u[dD][89abAB][0-9a-fA-F]{2}\\u[dD][c-fC-F][0-9a-fA-F]{2}'
            r'|(u[dD][89a-fA-F][0-9a-fA-F]{2})|.)')
_ESCAPE = re.compile(_ESCAPES, re.DOTALL)
_ESCAPE_BYTES = re.compile(_ESCAPES.encode(), re.DOTALL)


def whole_text(text: str) -> str:
    """Join two halves that stand together and mark every other half as unknown."""
    if text.isascii() or not _LONE.search(text):
        return text
    return text.encode('utf-16-le', 'surrogatepass').decode('utf-16-le', 'replace')


def whole_json(raw):
    """The same JSON document, as text or bytes, without a half character.

    The length stays the same, so a Content-Length header stays correct.
    """
    if isinstance(raw, bytes):
        if b'\\ud' not in raw and b'\\uD' not in raw:
            return raw
        return _ESCAPE_BYTES.sub(lambda match: b'\\ufffd' if match[1] else match[0], raw)
    if '\\ud' not in raw and '\\uD' not in raw:
        return raw
    return _ESCAPE.sub(lambda match: '\\ufffd' if match[1] else match[0], raw)


def load_json(raw):
    """Decode what a JavaScript program sent."""
    return json.loads(whole_json(raw))


class WholeTextMiddleware:
    """Repair the JSON of every request and socket message before it is read."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope['type'] == 'websocket':
            await self.app(scope, _whole_messages(receive), send)
        elif scope['type'] == 'http' and _has_json_body(scope):
            await self.app(scope, _whole_body(receive), send)
        else:
            await self.app(scope, receive, send)


def _has_json_body(scope) -> bool:
    kind = next((value for name, value in scope['headers'] if name.lower() == b'content-type'), b'')
    kind = kind.split(b';')[0].strip().lower()
    return kind == b'application/json' or kind.endswith(b'+json')


def _whole_messages(receive):
    async def repaired():
        message = await receive()
        if message['type'] == 'websocket.receive' and message.get('text'):
            return {**message, 'text': whole_json(message['text'])}
        return message
    return repaired


def _whole_body(receive):
    # An escape can be split between two parts of a body, so read it whole. The
    # services do the same before they decode it.
    done = False

    async def repaired():
        nonlocal done
        if done:
            return await receive()
        parts = []
        while True:
            message = await receive()
            if message['type'] != 'http.request':
                done = True
                return message
            parts.append(message.get('body', b''))
            if not message.get('more_body'):
                done = True
                return {'type': 'http.request', 'body': whole_json(b''.join(parts)), 'more_body': False}
    return repaired


class WholeDeltas:
    """A chat-completions stream whose pieces never end inside a character.

    Some services imitate a stream by cutting the finished answer into pieces,
    also between the two halves of an emoji. Such a half waits for the next piece.
    """
    _FIELDS = ('content', 'reasoning_content', 'reasoning')

    def __init__(self, stream):
        self._stream = stream
        self._iterator = None
        self._waiting = {}

    def __getattr__(self, name):
        return getattr(self._stream, name)

    def __aiter__(self):
        return self

    async def __anext__(self):
        if self._iterator is None:
            self._iterator = self._stream.__aiter__()
        chunk = await self._iterator.__anext__()
        for choice in getattr(chunk, 'choices', None) or []:
            delta = getattr(choice, 'delta', None)
            if delta is not None:
                self._repair(delta, last=getattr(choice, 'finish_reason', None) is not None)
        return chunk

    def _repair(self, delta, last):
        for field in self._FIELDS:
            self._piece(delta, field, field, last)
        for call in getattr(delta, 'tool_calls', None) or []:
            function = getattr(call, 'function', None)
            if function is not None:
                self._piece(function, 'arguments', ('arguments', getattr(call, 'index', None)), last)

    def _piece(self, owner, field, key, last):
        text = getattr(owner, field, None)
        waiting = self._waiting.get(key, '')
        if not isinstance(text, str) and not (last and waiting):
            return
        self._waiting.pop(key, None)
        joined = waiting + (text or '')
        if not last and joined and '\ud800' <= joined[-1] <= '\udbff':
            self._waiting[key] = joined[-1]
            joined = joined[:-1]
        joined = whole_text(joined)
        if joined != (text or ''):
            setattr(owner, field, joined)
