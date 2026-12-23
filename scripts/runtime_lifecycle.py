"""Shared process journals and bounded cross-process locks for local launchers."""
from __future__ import annotations

from contextlib import contextmanager
from functools import wraps
import errno
import json
import math
import os
from pathlib import Path
import time
from uuid import uuid4


@contextmanager
def operation_lock(path: Path, timeout: float = 240):
    """Lock one byte until the descriptor closes, including on process exit."""
    deadline = time.monotonic() + timeout
    with path.open("a+b") as handle:
        while True:
            try:
                if os.name == "nt":
                    import msvcrt
                    handle.seek(0)
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError as error:
                if error.errno not in {errno.EACCES, errno.EAGAIN, errno.EDEADLK}:
                    raise
                if time.monotonic() >= deadline:
                    raise TimeoutError("Another DeepSteam lifecycle operation is still running") from None
                time.sleep(0.1)
        yield


def serialized(location):
    """Resolve the installation-specific state path at operation time."""
    def decorate(function):
        @wraps(function)
        def guarded(*args, **kwargs):
            storage, path = location()
            storage.prepare(path.parent)
            with operation_lock(path):
                return function(*args, **kwargs)
        return guarded
    return decorate


def process_rows(path: Path, *, strict=False):
    """Corrupt evidence cannot authorize termination. A new start still checks ports."""
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(value, dict):
            raise ValueError
        entries = value.get("processes", [value])
        if not isinstance(entries, list):
            raise ValueError
        result = []
        for row in entries:
            if (isinstance(row, dict) and type(row.get("pid")) is int
                    and 0 < row["pid"] <= 0xFFFFFFFF
                    and type(row.get("created")) in (int, float)
                    and 0 < row["created"] < 1e12 and math.isfinite(row["created"])
                    and ("name" not in row or isinstance(row["name"], str))):
                result.append(row)
            elif strict:
                raise ValueError
        return result
    except FileNotFoundError:
        return []
    except (ValueError, RecursionError):
        if strict:
            raise RuntimeError("Cannot verify process ownership from the local record") from None
        return []


def atomic_record(path: Path, value):
    """Never expose truncated JSON to a concurrent status/cleanup operation."""
    pending = path.with_name(path.name + "." + uuid4().hex + ".tmp")
    try:
        pending.write_text(json.dumps(value, indent=2), encoding="utf-8")
        # A concurrent Windows reader can briefly hold the old file open.
        for attempt in range(10):
            try:
                pending.replace(path)
                return
            except PermissionError:
                if attempt == 9:
                    raise
                time.sleep(0.03)
    finally:
        pending.unlink(missing_ok=True)


def record_child(path: Path, child, *, previous=None, **fields):
    """Attach a launch correlation ID only to new children, never reused services."""
    import psutil
    try:
        row = {"pid": child.pid, "created": psutil.Process(child.pid).create_time(), **fields}
        launch = os.environ.get("DEEPSTEAM_DESKTOP_LAUNCH")
        if launch:
            row["desktop_launch"] = launch
        atomic_record(path, row if previous is None else {"processes": [*previous, row]})
        return row
    except BaseException:
        # This exact Popen handle is the only new child without a journal.
        if child.poll() is None:
            child.terminate()
            child.wait(timeout=10)
        raise


class Activity:
    """Tells a starting process that is slow from one that hangs.

    No number of seconds fits both. On an old computer a cold start reads thousands of files
    beside three other services and a virus scanner and needs minutes, but all that time it
    uses the processor or reads. A start that hangs does neither.
    """

    def __init__(self, pid):
        self._pid = pid
        self._processor, self._reads = 0.0, 0
        self._since = time.monotonic()

    def _work(self):
        import psutil
        try:
            process = psutil.Process(self._pid)
            times = process.cpu_times()
        except psutil.Error:
            return 0.0, 0
        try:
            reads = process.io_counters().read_count
        except (psutil.Error, AttributeError):
            reads = 0
        return times.user + times.system, reads

    def idle_seconds(self):
        """How long the process has done next to nothing."""
        processor, reads = self._work()
        now = time.monotonic()
        if processor - self._processor >= 0.2 or reads - self._reads >= 20:
            self._processor, self._reads, self._since = processor, reads, now
        return now - self._since


def terminate_owned(process):
    """The caller must first verify the recorded process identity and command."""
    import psutil
    try:
        targets = [*process.children(recursive=True), process]
    except psutil.NoSuchProcess:
        return
    for target in targets:
        try:
            target.terminate()
        except psutil.NoSuchProcess:
            pass
    _, alive = psutil.wait_procs(targets, timeout=8)
    for target in alive:
        try:
            target.kill()
        except psutil.NoSuchProcess:
            pass
    _, remaining = psutil.wait_procs(alive, timeout=3)
    if remaining:
        raise RuntimeError("Managed processes are still stopping; state retained")
