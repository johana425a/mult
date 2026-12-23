"""The saved list of knowledge bases (``kb_config.json``), changed by one at a time.

A change reads the whole list, alters it and writes it back. Two changes at the
same moment lose the one that was written first, and a list that could not be
read must never count as an empty one: the next change would save it, and
nothing but that one change would be left.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
import errno
import json
import logging
import os
from pathlib import Path
import sys
from threading import Lock, RLock
import time
from typing import Any

from deeptutor.services.file_io import read_text

logger = logging.getLogger(__name__)

# Windows' own waiting call asks again only after a whole second, and the page
# would stand still that long.
_ASK_AGAIN_SECONDS = 0.02


class CatalogUnreadable(RuntimeError):
    """The list is there, but it cannot be read at the moment."""

    def __init__(self) -> None:
        super().__init__("The list of knowledge bases cannot be read at the moment. Try again.")


class CatalogDamaged(CatalogUnreadable):
    """The file of the list does not hold a list."""


class _Owner:
    """Who holds one list in this process, and how many times over."""

    def __init__(self) -> None:
        self.lock = RLock()
        self.depth = 0


_owners: dict[Path, _Owner] = {}
_owners_lock = Lock()


def _owner_of(config_file: Path) -> _Owner:
    with _owners_lock:
        return _owners.setdefault(Path(config_file).resolve(), _Owner())


if sys.platform == "win32":
    import msvcrt

    def _claim(descriptor: int) -> None:
        while True:
            try:
                os.lseek(descriptor, 0, os.SEEK_SET)
                msvcrt.locking(descriptor, msvcrt.LK_NBLCK, 1)
                return
            except OSError as exc:
                if exc.errno not in {errno.EACCES, errno.EDEADLK}:
                    raise
            time.sleep(_ASK_AGAIN_SECONDS)

    def _give_back(descriptor: int) -> None:
        os.lseek(descriptor, 0, os.SEEK_SET)
        msvcrt.locking(descriptor, msvcrt.LK_UNLCK, 1)

else:
    import fcntl

    def _claim(descriptor: int) -> None:
        fcntl.flock(descriptor, fcntl.LOCK_EX)

    def _give_back(descriptor: int) -> None:
        fcntl.flock(descriptor, fcntl.LOCK_UN)


@contextmanager
def _alone_between_processes(lock_file: Path) -> Iterator[None]:
    lock_file.parent.mkdir(parents=True, exist_ok=True)
    # A file of its own: the list itself is replaced with every change.
    descriptor = os.open(lock_file, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        _claim(descriptor)
        try:
            yield
        finally:
            _give_back(descriptor)
    finally:
        os.close(descriptor)


@contextmanager
def catalog_lock(config_file: Path) -> Iterator[None]:
    """Keep every other change of this list out, in this process and in others.

    The thread that holds it may enter again. Never await inside: another task
    of the same thread would enter as well.
    """
    owner = _owner_of(config_file)
    with owner.lock:
        if owner.depth:
            owner.depth += 1
            try:
                yield
            finally:
                owner.depth -= 1
            return
        with _alone_between_processes(Path(config_file).resolve().with_suffix(".lock")):
            owner.depth = 1
            try:
                yield
            finally:
                owner.depth = 0


def read_catalog(config_file: Path) -> dict[str, Any]:
    """The saved list, or ``{}`` where none has been saved yet.

    Raises ``CatalogUnreadable`` for a list that is there but cannot be read.
    """
    path = Path(config_file)
    # Windows refuses to replace a file that is open for reading, and to open
    # one that is being replaced: within this process they take turns.
    with _owner_of(path).lock:
        try:
            text = read_text(path)
        except FileNotFoundError:
            return {}
        except UnicodeDecodeError as exc:
            raise CatalogDamaged from exc
        except OSError as exc:
            raise CatalogUnreadable from exc
    if not text.strip():
        return {}
    try:
        catalog = json.loads(text)
    except ValueError as exc:
        raise CatalogDamaged from exc
    if not isinstance(catalog, dict) or not isinstance(catalog.get("knowledge_bases", {}), dict):
        raise CatalogDamaged
    return catalog


def read_catalog_for_change(config_file: Path) -> dict[str, Any]:
    """The saved list, to be changed and saved inside :func:`catalog_lock`.

    A damaged list starts anew, and every knowledge base with a folder is found
    again. Those without one are named nowhere else, so the file is kept.
    """
    path = Path(config_file)
    try:
        return read_catalog(path)
    except CatalogDamaged:
        kept = path.with_name(f"{path.stem}.damaged-{datetime.now():%Y%m%d-%H%M%S}{path.suffix}")
        path.replace(kept)
        logger.error("The list of knowledge bases was damaged. It is kept as %s", kept.name)
        return {}


__all__ = [
    "CatalogDamaged",
    "CatalogUnreadable",
    "catalog_lock",
    "read_catalog",
    "read_catalog_for_change",
]
