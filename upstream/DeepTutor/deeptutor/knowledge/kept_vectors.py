"""The vectors of an index that is still being built, so that none is paid for twice.

An index is written as a whole at its end. When the app is closed or the
service fails before that, the next run of the same work takes what was already
answered from here and asks only for the rest. The file goes when an index is
published; it holds hashes of the passages and numbers, no text.
"""

from __future__ import annotations

from array import array
from hashlib import sha256
from pathlib import Path
import struct
import sys
import threading
from zlib import crc32

_NAME = ".indexing-vectors"
_HEAD = struct.Struct("<32sII")  # key, count of numbers, checksum of both and the numbers


class KeptVectors:
    def __init__(self, kb_dir: Path, model: object) -> None:
        self._path, self._model = kb_dir / _NAME, repr(model).encode()
        self._guard = threading.Lock()
        self._places, self._end = self._read()

    def get(self, texts: list[str]) -> list[list[float] | None]:
        places = [self._places.get(self._key(text)) for text in texts]
        if not any(places):
            return [None] * len(texts)
        found: list[list[float] | None] = []
        with self._path.open("rb") as file:
            for place in places:
                if place is None:
                    found.append(None)
                    continue
                file.seek(place[0])
                found.append(_numbers(file.read(place[1])))
        return found

    def keep(self, texts: list[str], vectors: list[list[float]]) -> None:
        """Added at once and closed again: on Windows an open file cannot be deleted."""
        with self._guard, self._path.open("r+b" if self._path.exists() else "w+b") as file:
            file.seek(self._end)
            for text, vector in zip(texts, vectors, strict=True):
                key, numbers = self._key(text), _bytes(vector)
                count = len(numbers) // 4
                file.write(_HEAD.pack(key, count, _checksum(key, count, numbers)) + numbers)
                self._places[key] = (file.tell() - len(numbers), len(numbers))
            file.truncate()
            self._end = file.tell()

    def _key(self, text: str) -> bytes:
        return sha256(self._model + b"\0" + text.encode("utf-8", "surrogatepass")).digest()

    def _read(self) -> tuple[dict[bytes, tuple[int, int]], int]:
        """Up to the first record that was not written to its end."""
        places: dict[bytes, tuple[int, int]] = {}
        end = 0
        try:
            with self._path.open("rb") as file:
                while len(head := file.read(_HEAD.size)) == _HEAD.size:
                    key, count, checksum = _HEAD.unpack(head)
                    numbers = file.read(count * 4)
                    if len(numbers) != count * 4 or checksum != _checksum(key, count, numbers):
                        break
                    places[key] = (end + _HEAD.size, len(numbers))
                    end = file.tell()
        except FileNotFoundError:
            pass
        return places, end


def forget_vectors(kb_dir: Path) -> None:
    (kb_dir / _NAME).unlink(missing_ok=True)


def _checksum(key: bytes, count: int, numbers: bytes) -> int:
    return crc32(numbers, crc32(key + count.to_bytes(4, "little")))


def _bytes(vector: list[float]) -> bytes:
    numbers = array("f", vector)
    if sys.byteorder == "big":
        numbers.byteswap()
    return numbers.tobytes()


def _numbers(data: bytes) -> list[float]:
    numbers = array("f", data)
    if sys.byteorder == "big":
        numbers.byteswap()
    return numbers.tolist()


__all__ = ["KeptVectors", "forget_vectors"]
