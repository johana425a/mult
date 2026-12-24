"""Save what can still be read from a damaged SQLite file (ADR 0025).

A drive that is pulled out in the middle of a write, a failing disk or a
program that synchronizes a half-copied file can damage a database. SQLite
then refuses every statement that meets the damaged place, for good. The
owner of a database lets ``prepared`` run its own set-up; a damaged file is
replaced there by a new one with every row that can still be read, and the
damaged one stays beside it.

The gateway and the learning service both use this, so it needs nothing but
the standard library. The learning service calls it through
deeptutor/services/database_rescue.py.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import closing, contextmanager
import glob
import json
import logging
import os
from pathlib import Path
import shutil
import sqlite3
import threading
import time
from typing import Any, TypeVar

from scripts.storage_paths import when_released

logger = logging.getLogger(__name__)
T = TypeVar("T")

_DAMAGE = (sqlite3.SQLITE_CORRUPT, sqlite3.SQLITE_NOTADB)
#: No row number is higher.
_LAST_ROW = 2**63 - 1
_BATCH = 500
#: A file that a running answer keeps open cannot be replaced on Windows.
_AGAIN_SECONDS = 20.0
#: Another process of the app may be at the same file right now.
_LEFT_SECONDS = 3600.0

#: What was replaced and not yet seen by the learner, in the folder of its owner.
REPORTS = "rescued-files.json"

#: Files in which damage was met, with the moment for the next attempt.
_seen: dict[str, float] = {}
_seen_lock = threading.Lock()
_rescue_lock = threading.RLock()
_reports_lock = threading.Lock()

Mend = Callable[[sqlite3.Connection], None]
Report = Callable[[dict[str, Any]], None]


def _code(error: BaseException) -> int:
    return (getattr(error, "sqlite_errorcode", None) or 0) & 0xFF


def is_damaged(error: BaseException) -> bool:
    """Whether SQLite says that the file itself is broken, not held or full."""
    return _code(error) in _DAMAGE


def _is_gap(error: BaseException) -> bool:
    """Within the copy of a damaged file: a place behind its end reads as a disk error."""
    return is_damaged(error) or _code(error) == sqlite3.SQLITE_IOERR


@contextmanager
def noticing_damage(path: Path) -> Iterator[None]:
    """Remember that a statement met a damaged place, so that ``prepared`` mends it."""
    try:
        yield
    except sqlite3.DatabaseError as error:
        if is_damaged(error):
            with _seen_lock:
                _seen.setdefault(str(path), 0.0)
        raise


def repeated(step: Callable[[], T]) -> T:
    """Run a step, and once more when it met a damaged place.

    The owner opens the file through ``prepared``, which mends it in between.
    """
    try:
        return step()
    except sqlite3.DatabaseError as error:
        if not is_damaged(error):
            raise
        return step()


def is_waiting(path: Path) -> bool:
    """Whether damage was met in this file and it is time to mend it."""
    return time.monotonic() >= _seen.get(str(path), float("inf"))


def prepared(
    path: Path, prepare: Callable[[], None], mend: Mend | None = None, report: Report | None = None
) -> None:
    """Run ``prepare``, the owner's own set-up of its tables, on a sound file.

    ``mend`` puts rows in order whose neighbours are lost. ``report`` tells
    the learner; a file that can be made again from others needs none.
    """
    if is_waiting(path):
        with _rescue_lock:
            if is_waiting(path):
                _replace_when_possible(path, mend, report)
    try:
        prepare()
        return
    except sqlite3.DatabaseError as error:
        if not is_damaged(error):
            raise
        logger.warning("%s is damaged (%s); saving what can be read", path.name, error)
    with _rescue_lock:
        # Another request may have replaced it in the meantime.
        if not _is_sound(path):
            _rescue(path, mend, report)
        prepare()


def _replace_when_possible(path: Path, mend: Mend | None, report: Report | None) -> None:
    try:
        if not _is_sound(path):
            _rescue(path, mend, report)
    except (OSError, sqlite3.OperationalError) as error:
        # It is in use, or the disk is full. What can be read stays in use.
        logger.warning("%s is damaged and could not be replaced yet: %s", path.name, error)
        with _seen_lock:
            _seen[str(path)] = time.monotonic() + _AGAIN_SECONDS
    else:
        with _seen_lock:
            _seen.pop(str(path), None)


def _is_sound(path: Path) -> bool:
    try:
        with closing(sqlite3.connect(path, timeout=30)) as conn:
            return conn.execute("PRAGMA quick_check(1)").fetchone()[0] == "ok"
    except sqlite3.DatabaseError as error:
        if is_damaged(error):
            return False
        raise


def _rescue(path: Path, mend: Mend | None, report: Report | None) -> None:
    kept = path.with_name(f"{path.name}.damaged-{time.strftime('%Y%m%d-%H%M%S')}")
    fresh = path.with_name(f"{path.name}.rescued-{os.getpid()}")
    log = path.with_name(path.name + "-wal")
    copies = [(path, kept)]
    if log.exists() and log.stat().st_size:
        # The last changes. SQLite finds them by the name.
        copies.append((log, kept.with_name(kept.name + "-wal")))
    try:
        for source, copy in copies:
            _copy_file(source, copy)
        for left in path.parent.glob(glob.escape(path.name) + ".rescued-*"):
            # The app was closed in the middle of an earlier attempt.
            if time.time() - left.stat().st_mtime > _LEFT_SECONDS:
                left.unlink()
        _discard(fresh)
        saved, gaps = _copy_readable(kept, fresh, mend)
        if _is_sound(path):
            # Another process of the app has replaced it in the meantime.
            _discard(fresh)
            _discard(kept)
            return
        # A log that stayed behind would be written into the new file.
        _discard(path, itself=False)
        _replace(fresh, path)
    except BaseException:
        # Nothing was replaced: the next start tries again.
        _discard(fresh)
        if path.exists():
            _discard(kept)
        raise
    # Opening the copy has made these.
    kept.with_name(kept.name + "-shm").unlink(missing_ok=True)
    changes = kept.with_name(kept.name + "-wal")
    if changes.exists() and not changes.stat().st_size:
        changes.unlink()
    logger.warning("Saved %s; damaged places left out: %s", json.dumps(saved), gaps)
    if report is not None:
        try:
            report({"time": time.time(), "kept": str(kept), "saved": saved, "gaps": gaps})
        except Exception:  # The rescue itself is done and must not fail over its report.
            logger.exception("The report on a rescued file could not be saved")


def _replace(source: Path, target: Path) -> None:
    when_released(lambda: os.replace(source, target))


def reports(file: Path) -> list[dict[str, Any]]:
    """What was saved from damaged files and not yet seen by the learner."""
    try:
        files = json.loads(when_released(lambda: file.read_text("utf-8"))).get("files")
    except (OSError, ValueError, AttributeError):
        return []
    return [entry for entry in files or [] if isinstance(entry, dict)]


def add_report(file: Path, entry: dict[str, Any]) -> None:
    with _reports_lock:
        _write_reports(file, [*reports(file), entry])


def forget_reports(file: Path, seen: list[str]) -> None:
    """The learner has read about these copies. The copies themselves stay."""
    with _reports_lock:
        found = reports(file)
        rest = [entry for entry in found if entry.get("kept") not in seen]
        if len(rest) < len(found):
            _write_reports(file, rest)


def _write_reports(file: Path, entries: list[dict[str, Any]]) -> None:
    file.parent.mkdir(parents=True, exist_ok=True)
    temporary = file.with_name(file.name + ".tmp")
    temporary.write_text(json.dumps({"files": entries}, ensure_ascii=False), encoding="utf-8")
    _replace(temporary, file)


def _copy_file(source: Path, copy: Path) -> None:
    """Copy a file also from a disk that cannot read some of its places any more."""
    page = 4096
    with open(source, "rb", buffering=0) as old, open(copy, "wb") as new:
        size = source.stat().st_size
        place, piece = 0, 256 * page
        while place < size:
            try:
                old.seek(place)
                data = old.read(piece)
            except OSError:
                if piece > page:
                    piece = page
                    continue
                if not source.exists():
                    # The drive is gone. That is no damage of the file.
                    raise
                data = bytes(min(page, size - place))
            if not data:
                break
            new.write(data)
            place += len(data)
            if place % (256 * page) == 0:
                piece = 256 * page
    shutil.copystat(source, copy)


def _discard(path: Path, *, itself: bool = True) -> None:
    for end in ("", "-journal", "-wal", "-shm") if itself else ("-journal", "-wal", "-shm"):
        path.with_name(path.name + end).unlink(missing_ok=True)


def _copy_readable(damaged: Path, fresh: Path, mend: Mend | None) -> tuple[dict[str, int], int]:
    saved: dict[str, int] = {}
    gaps = 0
    with closing(sqlite3.connect(damaged)) as old, closing(sqlite3.connect(fresh)) as new:
        # The damaged file stays as it was found.
        old.setconfig(sqlite3.SQLITE_DBCONFIG_NO_CKPT_ON_CLOSE, True)
        old.text_factory = lambda value: value.decode("utf-8", "replace")
        old.execute("PRAGMA query_only = ON")
        # Also read a file whose end is missing, and a list of tables with a
        # broken entry. SQLite allows both only to those who mend by hand.
        old.execute("PRAGMA writable_schema = ON")
        try:
            schema = old.execute(
                "SELECT type, name, sql FROM sqlite_master WHERE sql IS NOT NULL AND name NOT LIKE 'sqlite_%'"
            ).fetchall()
        except sqlite3.DatabaseError as error:
            if not _is_gap(error):
                raise
            # Not even the list of tables can be read. The owner makes them anew.
            return saved, 1
        with new:
            tables = [name for kind, name, _ in schema if kind == "table"]
            for kind, _, sql in schema:
                if kind == "table":
                    new.execute(sql)
            for table in tables:
                saved[table], lost = _copy_table(old, new, table)
                gaps += lost
            _copy_counters(old, new)
            _create(new, "index", schema)
            if mend is not None:
                mend(new)
            _let_go_of_lost_rows(new)
            for kind in ("view", "trigger"):
                _create(new, kind, schema)
            for setting in ("user_version", "application_id"):
                new.execute(f"PRAGMA {setting} = {int(old.execute(f'PRAGMA {setting}').fetchone()[0])}")
    return saved, gaps


def _create(new: sqlite3.Connection, wanted: str, schema: list[tuple[str, str, str]]) -> None:
    for kind, name, sql in schema:
        if kind == wanted:
            try:
                new.execute(sql)
            except sqlite3.DatabaseError as error:
                logger.warning("%s %s was left out: %s", kind, name, error)


def _let_go_of_lost_rows(new: sqlite3.Connection) -> None:
    """Do to rows whose owner is lost what their table asks for when it is deleted."""
    for table, number, _, reference in new.execute("PRAGMA foreign_key_check").fetchall():
        rule = next(row for row in new.execute(f"PRAGMA foreign_key_list({_quoted(table)})") if row[0] == reference)
        if rule[6] == "SET NULL":
            new.execute(f"UPDATE {_quoted(table)} SET {_quoted(rule[3])} = NULL WHERE rowid = ?", (number,))
        else:
            new.execute(f"DELETE FROM {_quoted(table)} WHERE rowid = ?", (number,))


def _quoted(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _copy_table(old: sqlite3.Connection, new: sqlite3.Connection, table: str) -> tuple[int, int]:
    columns = [row[1] for row in new.execute(f"PRAGMA table_info({_quoted(table)})")]
    names = ", ".join(map(_quoted, columns))
    insert = f"INSERT OR IGNORE INTO {_quoted(table)} (rowid, {names}) VALUES ({', '.join('?' * (len(columns) + 1))})"
    count = new.total_changes
    batch: list[tuple] = []
    gaps = 0
    for row in _readable_rows(old, f"SELECT rowid, {names} FROM {_quoted(table)} NOT INDEXED WHERE rowid > ? ORDER BY rowid"):
        if row is None:
            gaps += 1
            continue
        batch.append(row)
        if len(batch) >= _BATCH:
            new.executemany(insert, batch)
            batch.clear()
    new.executemany(insert, batch)
    return new.total_changes - count, gaps


def _readable_rows(old: sqlite3.Connection, query: str) -> Iterator[tuple | None]:
    """All rows that can be read, in order, and ``None`` for each damaged place."""

    def from_after(number: int) -> tuple | None:
        """The next row, ``()`` at the end, ``None`` where the file is damaged."""
        try:
            return old.execute(query + " LIMIT 1", (number,)).fetchone() or ()
        except sqlite3.DatabaseError as error:
            if not _is_gap(error):
                raise
            return None

    after = -_LAST_ROW - 1
    while True:
        try:
            for row in old.execute(query, (after,)):
                after = row[0]
                yield row
            return
        except sqlite3.DatabaseError as error:
            if not _is_gap(error):
                raise
        # Python reads one row ahead, so the last sound one is not out yet.
        row = from_after(after)
        if row == ():
            return
        if row:
            after = row[0]
            yield row
            continue
        yield None
        # A damaged place covers the rows of one page, or a whole branch. Take
        # longer steps until a row can be read, then look for the first one.
        behind, step = max(after, 0), 1
        while behind + step < _LAST_ROW and not from_after(behind + step):
            step *= 2
        near, far = behind, min(behind + step, _LAST_ROW)
        if far == _LAST_ROW:
            return
        while far - near > 1:
            middle = (near + far) // 2
            if from_after(middle):
                far = middle
            else:
                near = middle
        after = far


def _copy_counters(old: sqlite3.Connection, new: sqlite3.Connection) -> None:
    """Numbers that AUTOINCREMENT has given out are not given again."""
    try:
        counters = old.execute("SELECT name, seq FROM sqlite_sequence").fetchall()
    except sqlite3.DatabaseError:
        return
    for name, last in counters:
        if new.execute("UPDATE sqlite_sequence SET seq = max(seq, ?) WHERE name = ?", (last, name)).rowcount == 0:
            new.execute("INSERT INTO sqlite_sequence (name, seq) VALUES (?, ?)", (name, last))


__all__ = [
    "REPORTS", "add_report", "forget_reports", "is_damaged", "is_waiting", "noticing_damage", "prepared",
    "repeated", "reports",
]
