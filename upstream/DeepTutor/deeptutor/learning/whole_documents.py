"""The whole text of a long document, read behind the turn and kept on disk.

A turn cannot wait until a textbook of a thousand pages has been read, so
:mod:`~deeptutor.learning.workspace_sources` takes parts from all over it. This
module reads the rest while the learner goes on, and keeps the text for the
version of the file it came from. A lesson then finds a passage on any page
(ADR 0060).

What is kept is a copy of what the document reader said. It can be deleted at
any time; the next lesson reads the document again.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
import contextvars
import hashlib
import json
import logging
import os
from pathlib import Path
import threading
import time
from typing import Any
import uuid

logger = logging.getLogger(__name__)

#: About 2,500 dense pages. The text is searched, never sent as a whole.
MAX_LIBRARY_CHARS = 4_000_000
_FORMAT = 1
_KEPT_FILES = 40
#: A document that could not be read is not tried again with every message.
_RETRY_SECONDS = 600

_guard = threading.Lock()
_reading: dict[str, threading.Thread] = {}
_failed: dict[str, float] = {}


def _place(metadata: dict[str, Any]) -> Path:
    from deeptutor.services.path_service import get_path_service

    key = hashlib.sha256(f"{metadata['workspace_id']}:{metadata['path']}".encode()).hexdigest()
    return get_path_service().get_runtime_state_dir() / "document-text" / f"{key[:32]}.json"


def may_be_kept(metadata: dict[str, Any]) -> bool:
    """Whether some version of the document has been read to its end."""
    try:
        return _place(metadata).is_file()
    except OSError:
        return False


def load(metadata: dict[str, Any], sha256: str) -> dict[str, Any] | None:
    """The whole document, when it was read from this version of the file."""
    try:
        kept = json.loads(_place(metadata).read_text(encoding="utf-8"))
        document = kept["document"]
        if kept["format"] == _FORMAT and document["sha256"] == sha256 and document["units"]:
            return document
    except FileNotFoundError:
        pass
    except (OSError, ValueError, KeyError, TypeError):
        logger.warning("A kept document text could not be used; it will be read again")
    return None


def _keep(place: Path, document: dict[str, Any]) -> None:
    place.parent.mkdir(parents=True, exist_ok=True)
    temporary = place.with_name(f"{place.name}.{uuid.uuid4().hex}.tmp")
    try:
        text = json.dumps({"format": _FORMAT, "document": document}, ensure_ascii=False)
        temporary.write_text(text, encoding="utf-8")
        os.replace(temporary, place)
    finally:
        temporary.unlink(missing_ok=True)
    files = sorted(place.parent.glob("*.json"), key=lambda file: -file.stat().st_mtime)
    for old in files[_KEPT_FILES:]:
        old.unlink(missing_ok=True)


def read_behind(
    metadata: dict[str, Any],
    sha256: str,
    read: Callable[[], Awaitable[dict[str, Any]]],
) -> None:
    """Read the document to its end in a thread of its own; one at a time each.

    *read* runs there in a copy of the caller's context, which says whose
    workspace it is.
    """
    place = _place(metadata)
    key = f"{place}:{sha256}"

    def work() -> None:
        try:
            document = asyncio.run(read())
            if document["sha256"] != sha256:
                raise ValueError("the file changed while it was read")
            _keep(place, document)
        except Exception as error:
            with _guard:
                _failed[key] = time.monotonic()
            logger.warning("A long document was not read to its end: %s", error)
        finally:
            with _guard:
                _reading.pop(key, None)

    with _guard:
        failed = _failed.get(key)
        if key in _reading or failed is not None and time.monotonic() - failed < _RETRY_SECONDS:
            return
        _failed.pop(key, None)
        thread = threading.Thread(
            target=contextvars.copy_context().run,
            args=(work,),
            name="deeptutor-whole-document",
            daemon=True,
        )
        _reading[key] = thread
        thread.start()


def wait_until_read(timeout: float = 30.0) -> None:
    """For tests: until nothing is being read any more."""
    with _guard:
        threads = list(_reading.values())
    for thread in threads:
        thread.join(timeout)


__all__ = ["MAX_LIBRARY_CHARS", "load", "may_be_kept", "read_behind", "wait_until_read"]
