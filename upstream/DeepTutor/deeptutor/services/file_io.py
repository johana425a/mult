"""Small, dependency-free helpers for durable service files."""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path
import sqlite3
import tempfile
import threading
import time
from typing import Any, Callable, TypeVar
from urllib.parse import quote

logger = logging.getLogger(__name__)

T = TypeVar("T")

# fsync failures weaken the durability promise but do not corrupt the write:
# the replacement below still publishes complete content. Warn about them,
# rate-limited, so a failing disk fills the log once per interval instead of
# once per write.
_FSYNC_WARNING_INTERVAL_SECONDS = 60.0
_last_fsync_warning_at: float | None = None
_fsync_warning_lock = threading.Lock()


def _sync_to_disk(handle: Any, path: Path) -> None:
    """fsync *handle*, surfacing a failure as a rate-limited warning."""
    global _last_fsync_warning_at
    try:
        os.fsync(handle.fileno())
    except OSError as exc:
        now = time.monotonic()
        with _fsync_warning_lock:
            should_warn = (
                _last_fsync_warning_at is None
                or now - _last_fsync_warning_at >= _FSYNC_WARNING_INTERVAL_SECONDS
            )
            if should_warn:
                _last_fsync_warning_at = now
        if should_warn:
            logger.warning(
                "fsync failed while writing %s; the write succeeded but is not"
                " guaranteed durable on disk (%r)",
                path,
                exc,
            )


def _retry_permission_error(operation: Callable[[], T], *, max_retries: int) -> T:
    """Run *operation*, retrying a transient ``PermissionError`` with backoff.

    On Windows a file is occasionally locked by another process (antivirus,
    indexer, or a concurrent reader), which makes opening or replacing it
    raise ``PermissionError``. A short exponential backoff recovers in most
    cases; a lock that outlasts it is re-raised unchanged.
    """
    delay = 0.2
    for attempt in range(max_retries):
        try:
            return operation()
        except PermissionError:
            if attempt == max_retries - 1:
                raise
            time.sleep(delay)
            delay = min(delay * 2, 1.6)
    raise ValueError("max_retries must be at least 1")


def _atomic_replace(src: Path, dst: Path, *, max_retries: int = 5) -> None:
    """Replace *dst* with *src*, retrying on transient ``PermissionError``."""
    _retry_permission_error(lambda: src.replace(dst), max_retries=max_retries)


def read_text(path: Path, *, max_retries: int = 5) -> str:
    """Read a UTF-8 file written by the atomic helpers below.

    Reads use the writers' encoding instead of the locale default, and a
    transient Windows sharing lock gets the same bounded retry as writes.
    ``FileNotFoundError`` and decoding errors propagate immediately.
    """
    path = Path(path)
    return _retry_permission_error(
        lambda: path.read_text(encoding="utf-8"), max_retries=max_retries
    )


def file_identity(path: Path) -> tuple[int, int] | None:
    """Tells whether another file has taken the place of *path*. Nothing when there is none."""
    try:
        found = path.stat()
    except OSError:
        return None
    return found.st_dev, found.st_ino


_DATABASE_HELD = (sqlite3.SQLITE_CANTOPEN, sqlite3.SQLITE_READONLY)
_DATABASE_WAIT_SECONDS = 4.0
# SQLite repeats on its own for about 1.4 s, on Windows only.
_SLOW_OPEN_SECONDS = 1.0


def _database_held(exc: sqlite3.Error) -> bool:
    return getattr(exc, "sqlite_errorcode", 0) & 0xFF in _DATABASE_HELD


def _read_only_address(path: Path) -> str:
    """The address of a database that SQLite may only read.

    Quoted, because "#" and "%" of a folder's name mean something else in an
    address: for "C#notes" SQLite made an empty file "C" and read that one.
    """
    location = quote(path.absolute().as_posix())
    return f"file://{location if location.startswith('/') else '/' + location}?mode=ro"


def _takes_writes(connection: sqlite3.Connection) -> bool:
    """Try a write and take it back. ``BEGIN IMMEDIATE`` alone passes on a read-only file."""
    version = connection.execute("PRAGMA user_version").fetchone()[0]
    try:
        connection.execute("BEGIN IMMEDIATE")
        connection.execute(f"PRAGMA user_version = {version}")
    except sqlite3.OperationalError as exc:
        return not _database_held(exc)
    finally:
        connection.rollback()
    return True


def open_database(
    path: Path | str, *, read_only: bool = False, **options: Any
) -> sqlite3.Connection:
    """``sqlite3.connect`` that waits while another program holds the file.

    After its own repeats SQLite gives up, or it opens the file for reading
    only when the other program lets others read, and then the first write
    fails. A slow opening is therefore checked for writing too. A file that
    stays read-only is still handed out, for reading.
    """
    path = Path(path)
    address: Path | str = path
    if read_only:
        address, options["uri"] = _read_only_address(path), True
    started = time.monotonic()
    delay = 0.2
    while True:
        attempt = time.monotonic()
        connection = None
        try:
            connection = sqlite3.connect(address, **options)
            connection.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone()
            quick = time.monotonic() - attempt < _SLOW_OPEN_SECONDS
            ready = quick or read_only or _takes_writes(connection)
            failure = None
        except sqlite3.Error as exc:
            if connection is not None:
                connection.close()
            if not _database_held(exc):
                raise
            ready, failure = False, exc
        if ready:
            return connection
        # A file that is not there is no held file: its folder is gone.
        if time.monotonic() - started > _DATABASE_WAIT_SECONDS or not path.is_file():
            if failure is not None:
                raise failure
            return connection
        if failure is None:
            connection.close()
        time.sleep(delay)
        delay = min(delay * 2, 1.6)


def atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    """Write *payload* as UTF-8 JSON without exposing a partial target file."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            "w",
            encoding="utf-8",
            dir=str(path.parent),
            delete=False,
        ) as handle:
            temporary_path = Path(handle.name)
            json.dump(payload, handle, indent=2, ensure_ascii=False)
            handle.write("\n")
            handle.flush()
            _sync_to_disk(handle, path)
        _atomic_replace(temporary_path, path)
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)


def atomic_write_text(path: Path, text: str) -> None:
    """Write UTF-8 text with a same-directory atomic replacement."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            "w",
            encoding="utf-8",
            dir=str(path.parent),
            delete=False,
        ) as handle:
            temporary_path = Path(handle.name)
            handle.write(text)
            handle.flush()
            _sync_to_disk(handle, path)
        _atomic_replace(temporary_path, path)
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)


__all__ = ["atomic_write_json", "atomic_write_text", "file_identity", "open_database", "read_text"]
