"""A question is not refused because a scanner or a backup holds the database for a moment (ADR 0046)."""
from __future__ import annotations

import asyncio
from contextlib import closing
import os
import sqlite3
import threading
import time

import pytest

from deeptutor.services import file_io
from deeptutor.services.file_io import open_database
from deeptutor.services.session.sqlite_store import SQLiteSessionStore
from deeptutor.services.session.turn_rejection import describe_rejection


@pytest.fixture
def store(tmp_path):
    store = SQLiteSessionStore(db_path=tmp_path / "chat_history.db")
    store.make_ready()
    return store


@pytest.fixture
def waits(monkeypatch):
    """The pauses between two attempts; the clock moves by them only."""
    passed, real = [], sqlite3.connect
    clock = [100.0]

    def sleep(seconds):
        passed.append(seconds)
        clock[0] += seconds

    monkeypatch.setattr(file_io.time, "sleep", sleep)
    monkeypatch.setattr(file_io.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(sqlite3, "connect", real)
    return passed


def refuse(monkeypatch, times, code=sqlite3.SQLITE_CANTOPEN):
    real, left = sqlite3.connect, [times]

    def connect(path, **options):
        if left[0]:
            left[0] -= 1
            error = sqlite3.OperationalError("unable to open database file")
            error.sqlite_errorcode = code
            raise error
        return real(path, **options)

    monkeypatch.setattr(sqlite3, "connect", connect)


def test_a_conversation_is_saved_when_the_file_is_free_again(store, waits, monkeypatch):
    refuse(monkeypatch, 3)
    session = asyncio.run(store.create_session("酶"))
    assert waits == [0.2, 0.4, 0.8] and asyncio.run(store.get_session(session["id"]))["title"] == "酶"


def test_a_file_that_stays_held_names_the_cause(store, waits, monkeypatch):
    refuse(monkeypatch, 100)
    with pytest.raises(sqlite3.OperationalError) as caught:
        asyncio.run(store.create_session("酶"))
    assert 4 < sum(waits) < 7
    refusal = describe_rejection(caught.value, language="zh")
    assert refusal["metadata"]["reason"] == "workspace_folder_read_only" and refusal["metadata"]["retryable"]


def test_nobody_waits_for_a_folder_that_is_gone_or_for_another_fault(store, waits, monkeypatch, tmp_path):
    with pytest.raises(sqlite3.OperationalError):
        open_database(tmp_path / "gone" / "chat_history.db")
    refuse(monkeypatch, 1, sqlite3.SQLITE_IOERR)
    with pytest.raises(sqlite3.OperationalError):
        open_database(store.db_path)
    (tmp_path / "damaged.db").write_bytes(b"no database" * 100)
    with pytest.raises(sqlite3.DatabaseError):
        open_database(tmp_path / "damaged.db")
    assert waits == []


@pytest.mark.parametrize("times", [2, 100])
def test_a_file_that_others_may_only_read_is_waited_for(store, waits, monkeypatch, times):
    session = asyncio.run(store.create_session("酶"))["id"]
    left = [times]

    def held(path):
        assert path == store.db_path
        left[0] -= 1
        return left[0] >= 0

    monkeypatch.setattr(file_io, "_held_by_another_program", held)
    with closing(open_database(store.db_path)) as conn:
        assert conn.execute("SELECT id FROM sessions").fetchall() == [(session,)]
    # Held for good: the conversations can still be read, and nobody waits longer than that.
    assert waits == ([0.2, 0.4] if times == 2 else [0.2, 0.4, 0.8, 1.6, 1.6])
    with closing(open_database(store.db_path, read_only=True)):
        assert len(waits) <= 5


@pytest.mark.skipif(os.name != "nt", reason="Only Windows lets a program keep others from a file")
@pytest.mark.parametrize("share", [0, 1], ids=["nobody", "readers"])
def test_a_program_that_really_holds_the_file(store, share):
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateFileW.restype = wintypes.HANDLE
    kernel32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
                                     wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]

    def hold(seconds):
        handle = kernel32.CreateFileW(str(store.db_path), 0x80000000, share, None, 3, 0, None)
        assert handle not in (None, wintypes.HANDLE(-1).value), ctypes.get_last_error()
        release = threading.Timer(seconds, kernel32.CloseHandle, [handle])
        release.start()
        return release

    # SQLite alone gives up, or opens the file for reading without a word.
    release = hold(2.5)
    assert file_io._held_by_another_program(store.db_path)
    with pytest.raises(sqlite3.OperationalError, match="unable to open|readonly"):
        with closing(sqlite3.connect(store.db_path, timeout=30)) as conn:
            conn.execute("CREATE TABLE alone (x)")
    release.join()
    assert not file_io._held_by_another_program(store.db_path)

    release, started = hold(2.5), time.monotonic()
    session = asyncio.run(store.create_session("酶"))
    assert time.monotonic() - started > 2
    release.join()
    assert asyncio.run(store.get_session(session["id"]))["title"] == "酶"


@pytest.mark.skipif(os.name != "nt", reason="The attribute of Windows")
def test_a_write_protected_file_is_opened_for_reading_at_once(store):
    session = asyncio.run(store.create_session("酶"))["id"]
    os.chmod(store.db_path, 0o444)
    started = time.monotonic()
    try:
        with closing(open_database(store.db_path)) as conn:
            assert conn.execute("SELECT id FROM sessions").fetchall() == [(session,)]
    finally:
        os.chmod(store.db_path, 0o666)
    assert time.monotonic() - started < 2
