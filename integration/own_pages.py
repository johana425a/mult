"""Answer the app's own pages and the programs of this computer, no website (ADR 0017).

The backend listens on 127.0.0.1 only and asks nobody to sign in. The browser on
the same computer sends there whatever any open website asks it to send, so the
address alone keeps no website away from the learner's conversations and notes.

* A browser names the page that asks as ``Origin``: whenever it asks another
  address, changes something or opens a socket.
* A website can let its own name point to 127.0.0.1. Its page then asks "its own"
  address, without an ``Origin``, but the browser still names the website as
  ``Host``. Behind the page server that name stands in ``x-deeptutor-frontend-host``.

A program sends no ``Origin`` and asks the address itself. What another program of
the same Windows account does is not decided here.
"""
from __future__ import annotations

from starlette.responses import JSONResponse
from starlette.websockets import WebSocketClose

NAMES = frozenset({'127.0.0.1', 'localhost'})
#: The portal, the learning pages and the classroom. The window sends the same names.
PAGES = frozenset(f'http://{name}:{port}' for name in NAMES for port in (3791, 3792, 3793))
_ASKED = (b'host', b'x-deeptutor-frontend-host')
REFUSED = 'DeepSteam answers only its own pages, not websites.'

_in_force = False


class OwnPagesOnly:
    """The outermost layer: a refused request reaches nothing behind it."""

    def __init__(self, app, names=NAMES, pages=PAGES):
        self.app, self.names, self.pages = app, names, pages

    async def __call__(self, scope, receive, send):
        if scope['type'] not in ('http', 'websocket') or self.own(scope['headers']):
            answer = self.app
        elif scope['type'] == 'http':
            answer = JSONResponse({'detail': REFUSED, 'code': 'foreign_page'}, 403)
        else:
            answer = WebSocketClose(1008, REFUSED)
        await answer(scope, receive, send)

    def own(self, headers) -> bool:
        for header, value in headers:
            said = value.decode('latin-1').strip().lower()
            if header == b'origin' and said not in self.pages:
                return False
            if header in _ASKED and said.split(':')[0] not in self.names:
                return False
        return True


def install(app) -> None:
    """For a server that listens on 127.0.0.1 only."""
    global _in_force
    app.add_middleware(OwnPagesOnly)
    _in_force = True


def in_force() -> bool:
    return _in_force
