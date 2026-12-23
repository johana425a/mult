"""Time in which this program could do something (ADR 0036).

Windows counts a closed lid in every clock that Python reads. When it was
opened again every limit had run out at once: the reading of a long scan, the
index of a knowledge base, the second try after a broken connection. The clock
here stands still while the computer sleeps, and ``run`` and ``AwakeLoop`` give
it to asyncio. ``integration/harness/awake.mjs`` is the same for the Host.
"""
from __future__ import annotations

import asyncio
import sys
import threading
import time

#: How often somebody looks at the clock while nothing else does.
_LOOK_SECONDS = 5.0
#: Work that holds the program up takes a moment, a closed lid takes longer.
_STOOD_STILL_SECONDS = 20.0


class AwakeClock:
    """``time.monotonic()`` without the time in which nobody could look at it."""

    def __init__(self, read=time.monotonic) -> None:
        self._read = read
        self._guard = threading.Lock()
        self._seen = read()
        self._away = 0.0
        self._watched = False

    def seconds(self) -> float:
        with self._guard:
            now = self._read()
            if now - self._seen > _STOOD_STILL_SECONDS and self._watched:
                self._away += now - self._seen
            self._seen = now
            if not self._watched:
                # Without somebody who looks, a quiet program would pass for a sleeping computer.
                self._watched = True
                threading.Thread(target=self._watch, name="deepsteam-awake", daemon=True).start()
            return now - self._away

    def _watch(self) -> None:
        while True:
            time.sleep(_LOOK_SECONDS)
            self.seconds()


seconds = AwakeClock().seconds


class AwakeLoop(asyncio.ProactorEventLoop if sys.platform == "win32" else asyncio.SelectorEventLoop):
    """No limit of asyncio, nor of a library on it, runs out because the lid was closed."""

    def time(self) -> float:
        return seconds()


def run(work):
    """``asyncio.run()`` for a thread of its own."""
    return asyncio.run(work, loop_factory=AwakeLoop)
