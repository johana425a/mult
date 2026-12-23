"""Files on their way to the page, and how they give way when they have to move.

Windows does not let anyone move, replace or delete a file that is open, nor a folder that
holds one. The player of a lecture keeps its file open as long as it is on the screen, also
while it is paused. So the transcript of a lecture that was already being watched could not be
stored, and a reading on the screen could not be deleted.

``given_way`` lets a short transfer end and stops a long one. The player notices and asks for
the rest again by itself. Until the file has been moved, that request waits.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
import os
import threading
from typing import BinaryIO
from weakref import WeakSet

# Longer than any move takes, so that one that hangs does not keep a page waiting for ever.
_LONGEST_WAIT_SECONDS = 20.0
# A page or a picture has arrived by then. What is left is a player, or a very large file.
_SHORT_TRANSFER_SECONDS = 0.3

_change = threading.Condition()
_on_show: WeakSet[ShownFile] = WeakSet()
_moving: list[str] = []


def _place(path: str | os.PathLike[str]) -> str:
    return os.path.normcase(os.path.realpath(path))


def _belongs(place: str, folder: str) -> bool:
    return place == folder or place.startswith(folder.rstrip(os.sep) + os.sep)


class ShownFile:
    """One file that the page is being sent. It reads as ended once the file had to move."""

    def __init__(self, path: str | os.PathLike[str]) -> None:
        self.place = _place(path)
        self._turn = threading.Lock()
        self._file: BinaryIO | None = None
        with self._turn:
            with _change:
                _change.wait_for(
                    lambda: not any(_belongs(self.place, moving) for moving in _moving),
                    _LONGEST_WAIT_SECONDS,
                )
                _on_show.add(self)
            # From here on a move waits for this one, so a slow disk delays only its own files.
            try:
                self._file = open(path, "rb", buffering=0)  # noqa: SIM115 - closed by close()
                self.stat = os.fstat(self._file.fileno())
            except BaseException:
                self._forget()
                raise

    def read(self, start: int, size: int) -> bytes:
        with self._turn:
            if self._file is None:
                return b""
            self._file.seek(start)
            return self._file.read(size)

    def close(self) -> None:
        with self._turn:
            if self._file is not None:
                self._file.close()
                self._file = None
        self._forget()

    def _forget(self) -> None:
        with _change:
            _on_show.discard(self)
            _change.notify_all()


@contextmanager
def given_way(*paths: str | os.PathLike[str]) -> Iterator[None]:
    """While this runs, none of these files is on its way to the page, nor one in these folders."""
    places = [_place(path) for path in paths]

    def still_shown() -> list[ShownFile]:
        return [
            shown for shown in _on_show if any(_belongs(shown.place, place) for place in places)
        ]

    with _change:
        _moving.extend(places)
    try:
        with _change:
            _change.wait_for(lambda: not still_shown(), _SHORT_TRANSFER_SECONDS)
            too_long = still_shown()
        for shown in too_long:
            shown.close()
        yield
    finally:
        with _change:
            for place in places:
                _moving.remove(place)
            _change.notify_all()


__all__ = ["ShownFile", "given_way"]
