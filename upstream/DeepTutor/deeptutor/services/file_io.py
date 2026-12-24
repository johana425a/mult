"""Small, dependency-free helpers for durable service files."""

from __future__ import annotations

import asyncio
from contextlib import ExitStack
import json
import logging
import os
from pathlib import Path
import shutil
import sqlite3
import stat
import tempfile
import threading
import time
from typing import Any, Callable, TypeVar
from urllib.parse import quote

from deeptutor.services.shown_files import given_way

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


def _retry_permission_error(
    operation: Callable[[], T], *, max_retries: int, moving: tuple[Path, ...] = ()
) -> T:
    """Run *operation*, retrying a transient ``PermissionError`` with backoff.

    On Windows a file is occasionally locked by another process (antivirus,
    indexer, or a concurrent reader), which makes opening or replacing it
    raise ``PermissionError``. A short exponential backoff recovers in most
    cases; a lock that outlasts it is re-raised unchanged.

    *moving* names the files or folders that the operation moves, replaces or
    deletes. If the page is just being sent one of them, that transfer gives
    way before the second try.
    """
    delay = 0.2
    with ExitStack() as cleared:
        for attempt in range(max_retries):
            try:
                return operation()
            except PermissionError:
                if attempt == max_retries - 1:
                    raise
            time.sleep(delay)
            delay = min(delay * 2, 1.6)
            if moving and attempt == 0:
                cleared.enter_context(given_way(*moving))
    raise ValueError("max_retries must be at least 1")


async def finish_writing(operation: Callable[..., T], *args: Any) -> T:
    """Change files in a thread, beside the event loop, and return only when it has ended.

    Cancelling an await does not stop its thread. Whoever goes on before the
    thread has ended removes a file that it still reads, or gives up the
    workspace that it still writes.
    """
    worker = asyncio.create_task(asyncio.to_thread(operation, *args))
    try:
        return await asyncio.shield(worker)
    except asyncio.CancelledError:
        while not worker.done():  # A second cancellation changes nothing about that.
            try:
                await asyncio.shield(worker)
            except asyncio.CancelledError:
                continue
            except Exception:
                break
        if not worker.cancelled():
            worker.exception()  # Whoever cancelled does not ask how it ended.
        raise


def _atomic_replace(src: Path, dst: Path, *, max_retries: int = 5) -> None:
    """Replace *dst* with *src*, retrying on transient ``PermissionError``."""
    _retry_permission_error(
        lambda: src.replace(dst), max_retries=max_retries, moving=(src, dst)
    )


def remove_file(path: Path, *, max_retries: int = 5) -> None:
    """Delete *path* if it is there, also while the page is showing it."""
    path = Path(path)
    _retry_permission_error(
        lambda: path.unlink(missing_ok=True), max_retries=max_retries, moving=(path,)
    )


def remove_folder(folder: Path, *, patience: float = 3.0) -> list[Path]:
    """Delete *folder* with everything in it, and return the files that stayed.

    On Windows a file stays while another program has it open. The call tries
    again for *patience* seconds, and always deletes everything else.
    """
    folder = Path(folder)
    give_up = time.monotonic() + patience
    tries = 0
    with given_way(folder):
        while True:
            shutil.rmtree(folder, onerror=_make_writable)
            tries += 1
            if not folder.exists():
                return []
            # What was marked read-only goes in the second round.
            if tries > 1 and time.monotonic() >= give_up:
                return [path for path in folder.rglob("*") if not path.is_dir()] or [folder]
            time.sleep(0.1)


def _make_writable(_function: Callable[..., object], name: str, _error: object) -> None:
    """A file marked read-only cannot be deleted on Windows. The next round deletes it."""
    try:
        mode = os.stat(name).st_mode
        # A folder without the right to enter it could never be emptied.
        os.chmod(name, mode | stat.S_IWRITE | (stat.S_IXUSR if stat.S_ISDIR(mode) else 0))
    except OSError:
        pass


def file_in_use(error: BaseException, name: str = "") -> str | None:
    """What to tell the learner when another program has a file open, or None for another error."""
    # Windows: a folder that holds an open file, an open file, a part of a file that is locked.
    if not isinstance(error, PermissionError) or getattr(error, "winerror", 0) not in (5, 32, 33):
        return None
    return opened_elsewhere(name)


def opened_elsewhere(name: str = "") -> str:
    if name:
        return f'"{name}" is open in another program. Close it there, then try again.'
    return "A file that has to change is open in another program. Close it there, then try again."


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


_DATABASE_WAIT_SECONDS = 4.0
# ERROR_SHARING_VIOLATION and ERROR_LOCK_VIOLATION.
_HELD_ON_WINDOWS = (32, 33)


def _held_by_another_program(path: Path) -> bool:
    """Whether SQLite could not write to the file now. Only Windows lets a program keep others out.

    SQLite does not say it: when the other program lets others read, it opens
    the file for reading, and the first write fails.
    """
    if os.name != "nt":
        # Closing a second handle would also end the locks of SQLite's own there.
        return False
    import _winapi

    try:
        handle = _winapi.CreateFile(
            str(path),
            _winapi.GENERIC_READ | _winapi.GENERIC_WRITE,
            1 | 2,  # FILE_SHARE_READ and FILE_SHARE_WRITE, like SQLite
            _winapi.NULL,
            _winapi.OPEN_EXISTING,
            0,
            _winapi.NULL,
        )
    except OSError as exc:
        return exc.winerror in _HELD_ON_WINDOWS
    _winapi.CloseHandle(handle)
    return False


def _read_only_address(path: Path) -> str:
    """The address of a database that SQLite may only read.

    Quoted, because "#" and "%" of a folder's name mean something else in an
    address: for "C#notes" SQLite made an empty file "C" and read that one.
    """
    location = quote(path.absolute().as_posix())
    return f"file://{location if location.startswith('/') else '/' + location}?mode=ro"


def open_database(
    path: Path | str, *, read_only: bool = False, **options: Any
) -> sqlite3.Connection:
    """``sqlite3.connect`` that waits while another program holds the file.

    A file that stays held is handed out as SQLite opens it: for reading, or
    not at all.
    """
    path = Path(path)
    address: Path | str = path
    if read_only:
        address, options["uri"] = _read_only_address(path), True
    started = time.monotonic()
    delay = 0.2
    while True:
        patient = time.monotonic() - started <= _DATABASE_WAIT_SECONDS
        if read_only or not patient or not _held_by_another_program(path):
            connection = None
            try:
                connection = sqlite3.connect(address, **options)
                connection.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone()
                return connection
            except sqlite3.Error as exc:
                if connection is not None:
                    connection.close()
                # A file that is not there is no held file: its folder is gone.
                held = getattr(exc, "sqlite_errorcode", 0) & 0xFF == sqlite3.SQLITE_CANTOPEN
                if not (held and patient and path.is_file()):
                    raise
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


__all__ = [
    "atomic_write_json",
    "atomic_write_text",
    "file_identity",
    "file_in_use",
    "finish_writing",
    "open_database",
    "opened_elsewhere",
    "read_text",
    "remove_file",
    "remove_folder",
]
