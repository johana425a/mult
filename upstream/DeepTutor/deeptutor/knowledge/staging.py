#!/usr/bin/env python
"""Shared staging rule for putting source documents into a KB's ``raw/`` tree.

A docs directory, an added file, an upload and an archive can all bring a
document under a name that is taken. Only one place should answer what happens
then, or the entry points drift apart: the incremental path kept both files
while the create path copied straight onto the taken name and indexed only the
last one, silently losing the rest (#2041), and an upload replaced the file and
left its old text in the index.
"""

from __future__ import annotations

from collections.abc import Container
import hashlib
import itertools
from pathlib import Path
import shutil
from typing import BinaryIO

# What Windows allows for one name.
_LONGEST_NAME = 255


def _hash(handle: BinaryIO) -> str:
    sha256_hash = hashlib.sha256()
    handle.seek(0)
    for block in iter(lambda: handle.read(65536), b""):
        sha256_hash.update(block)
    return sha256_hash.hexdigest()


def content_hash(file_path: Path) -> str:
    """SHA-256 of a file, streamed in blocks so large documents stay off memory."""
    with open(file_path, "rb") as handle:
        return _hash(handle)


def _sibling(path: Path, number: int) -> Path:
    """``Slides.pdf`` → ``Slides (2).pdf``."""
    ending = f" ({number}){path.suffix}"
    return path.with_name(path.stem[: _LONGEST_NAME - len(ending)] + ending)


def _write_new(source: BinaryIO, path: Path) -> None:
    """Write a file that must not exist yet; leave nothing behind on failure."""
    sink = open(path, "xb")
    try:
        with sink:
            source.seek(0)
            shutil.copyfileobj(source, sink, 1 << 20)
    except BaseException:
        path.unlink(missing_ok=True)
        raise


def store_document(
    source: BinaryIO,
    wanted: Path,
    *,
    source_hash: str | None = None,
    taken_names: Container[str] = (),
) -> tuple[Path, bool]:
    """Write *source* to *wanted* without replacing a different document.

    Two files can share a name and hold different content: a docs tree with a
    README.md per folder, or the slides of last year and of this one. The one
    that is there stays, and the newcomer takes the next free name, so both get
    indexed. A name that holds the same content is used again.

    ``taken_names`` lists names (case-folded) that documents elsewhere in the KB
    have, for an engine that knows a document by its name alone.

    Returns where the document is, and whether it was written.
    """
    for number in itertools.count(1):
        path = wanted if number == 1 else _sibling(wanted, number)
        if path.is_file():
            source_hash = source_hash or _hash(source)
            if source_hash == content_hash(path):
                return path, False
        elif not path.exists() and path.name.casefold() not in taken_names:
            try:
                _write_new(source, path)
            except FileExistsError:
                # Another upload took the name just now.
                continue
            return path, True
    raise AssertionError("unreachable")  # pragma: no cover


def stage_source(
    source_path: Path,
    dest_path: Path,
    *,
    source_hash: str | None = None,
) -> tuple[Path, bool]:
    """:func:`store_document` for a file on disk, which keeps its dates."""
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    with open(source_path, "rb") as source:
        staged, written = store_document(source, dest_path, source_hash=source_hash)
    if written:
        shutil.copystat(source_path, staged)
    return staged, written


__all__ = ["content_hash", "stage_source", "store_document"]
